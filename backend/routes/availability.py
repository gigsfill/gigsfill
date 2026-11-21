"""
Artist Availability / Blackout Dates
=====================================
Artists can block date ranges to prevent bookings on dates they're unavailable.
Venues see unavailable artists greyed out in search.
Booking attempts on blacked-out dates are rejected.

Endpoints:
  GET    /api/artists/{artist_id}/availability          — get blackout dates
  POST   /api/artists/{artist_id}/availability          — add blackout range
  DELETE /api/artists/{artist_id}/availability/{id}     — remove blackout
  GET    /api/artists/{artist_id}/available             — check if available on date
"""
import logging
from datetime import date, datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from backend.routes.auth import get_current_user
from backend.db import get_db
from backend.utils import check_artist_access
from backend.services.member_availability import COMMITTED_SLOT_STATUSES as _COMMITTED

logger = logging.getLogger("gigsfill.availability")
router = APIRouter()

_TABLE_CREATED_ARTIST_AVAILABILITY = False

def _parse_date(s) -> date:
    """Parse YYYY-MM-DD string to date object."""
    try:
        return datetime.strptime(str(s), "%Y-%m-%d").date()
    except Exception:
        raise HTTPException(400, f"Invalid date format: {s}. Use YYYY-MM-DD")


# ── GET BLACKOUT DATES ─────────────────────────────────────────────────────────
def _other_band_commitments(db, artist_id: int, start: str, end: str):
    """Days a member of this band is already playing with a DIFFERENT band.

    Derived, never stored. Writing these as rows at booking time would mean
    deleting them again on every cancel, decline, date change and roster
    change — and the three cancellation endpoints in gigs.py are already the
    place this codebase most often fixes one path and misses another. A stale
    "unavailable" is worse than none, so this is computed on read and is
    always right.

    Returns {day: [{user_id, name, with_artist}]}. `with_artist` is the band
    they are playing with, and the CALLER must only ever reveal it to that
    person about themselves: band A has no business being told its singer is
    playing with band B. It is carried because the booker seeing their OWN
    conflict was being told "you have this date blocked" and sent to an
    availability page with nothing on it (2026-11-17) -- their own booking is
    not a secret from them.
    """
    rows = db.execute(text(f"""
        SELECT date(g.date) AS day,
               eu.user_id AS user_id,
               COALESCE(NULLIF(TRIM(u.first_name || ' ' || u.last_name), ''), u.email) AS name,
               a2.name AS with_artist,
               v.venue_name AS with_venue,
               COALESCE(gs.start_time, g.start_time) AS with_time
        FROM (
            SELECT user_id FROM artists WHERE id = :aid AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = :aid
        ) eu
        JOIN users u ON u.id = eu.user_id
        JOIN (
            SELECT id, name, user_id AS member_id FROM artists
            WHERE user_id IS NOT NULL AND deleted_at IS NULL
            UNION
            SELECT a.id, a.name, e.user_id FROM artists a
            JOIN entity_users e ON e.entity_type = 'artist' AND e.entity_id = a.id
            WHERE a.deleted_at IS NULL
        ) a2 ON a2.member_id = eu.user_id AND a2.id <> :aid
        JOIN gig_slots gs ON gs.artist_id = a2.id AND gs.status IN {_COMMITTED}
        JOIN gigs g ON g.id = gs.gig_id
        LEFT JOIN venues v ON v.id = g.venue_id
        WHERE date(g.date) BETWEEN date(:s) AND date(:e)

        UNION

        -- Gigs booked outside GigsFill block the night just as firmly.
        SELECT date(x.date) AS day,
               eu.user_id AS user_id,
               COALESCE(NULLIF(TRIM(u.first_name || ' ' || u.last_name), ''), u.email) AS name,
               NULL AS with_artist,
               x.venue_name AS with_venue,
               x.start_time AS with_time
        FROM (
            SELECT user_id FROM artists WHERE id = :aid AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = :aid
        ) eu
        JOIN users u ON u.id = eu.user_id
        JOIN (
            SELECT id, user_id AS member_id FROM artists
            WHERE user_id IS NOT NULL AND deleted_at IS NULL
            UNION
            SELECT a.id, e.user_id FROM artists a
            JOIN entity_users e ON e.entity_type = 'artist' AND e.entity_id = a.id
            WHERE a.deleted_at IS NULL
        ) a3 ON a3.member_id = eu.user_id AND a3.id <> :aid
        JOIN artist_external_gigs x ON x.artist_id = a3.id
        WHERE date(x.date) BETWEEN date(:s) AND date(:e)
    """), {"aid": artist_id, "s": start, "e": end}).mappings().all()

    out = {}
    for r in rows:
        day = str(r["day"])[:10]
        bucket = out.setdefault(day, [])
        # One member double-booked with two other bands on one night is still
        # one unavailable person for this band; keep the first.
        if any(x["user_id"] == r["user_id"] for x in bucket):
            continue
        bucket.append({"user_id": r["user_id"], "name": r["name"],
                       "with_artist": r["with_artist"],
                       "with_venue": r["with_venue"],
                       "with_time": r["with_time"]})
    return out


def _member_blackouts_for_gig(db, artist_id: int, gig_date: str,
                              current_user_id: int = None):
    """Members who have marked themselves off on a gig date.

    Drives the booking warning: "Scott is away that night — book anyway?".
    SOFT by design. A four-piece that also plays as a duo has to stay bookable
    when the drummer is out, so this never blocks; it only names who is away
    and lets the band decide.

    Returns {user_id, name, scope, is_self, locked, with_artist,
    blackout_start, blackout_end, reason}. The two blackout_* keys are the gig
    date repeated and reason is always "": both are kept so the existing
    booking-precheck modal keeps working without a rewrite.

    `locked` marks a row DERIVED from a booking rather than a day somebody
    marked off -- there is nothing to clear for one of those, which is why
    the booking popup must not send its owner to the availability page
    (2026-11-17). `with_artist` names the band, and is filled in only for the
    person it is about.

    NOTE gigs.py imports this inside a try/except that falls back to an empty
    list, so if this function goes missing the warning silently stops
    appearing rather than erroring. tests/test_band_calendar.py pins it.
    """
    if not gig_date:
        return []
    gd = str(gig_date)[:10]
    rows = db.execute(text("""
        SELECT d.user_id, d.artist_id,
               COALESCE(NULLIF(TRIM(u.first_name || ' ' || u.last_name), ''), u.email) AS name
        FROM member_days_off d
        JOIN users u ON u.id = d.user_id
        WHERE (d.artist_id = 0 OR d.artist_id = :aid)
          AND d.user_id IN (
            SELECT user_id FROM artists WHERE id = :aid AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = :aid
          )
          AND date(d.day) = date(:gd)
    """), {"aid": artist_id, "gd": gd}).mappings().all()

    out, seen = [], set()
    for r in rows:
        # Someone can hold both a global row and a band row for the same day.
        # That is one unavailable person, not two.
        if r["user_id"] in seen:
            continue
        seen.add(r["user_id"])
        out.append({
            "user_id": r["user_id"],
            "name": r["name"],
            "scope": "all" if not r["artist_id"] else "band",
            "blackout_start": gd,
            "blackout_end": gd,
            "reason": "",
            "is_self": (current_user_id is not None and r["user_id"] == current_user_id),
        })

    # A member already playing with another band that night is unavailable
    # whether or not they remembered to click the day — which is the point:
    # nobody has to maintain it.
    for p in _other_band_commitments(db, artist_id, gd, gd).get(gd, []):
        _mine = (current_user_id is not None
                 and p["user_id"] == current_user_id)
        prior = next((x for x in out if x["user_id"] == p["user_id"]), None)
        if prior:
            prior["locked"] = True
            # Their own booking is not a secret from them -- see the privacy
            # note on `_other_band_commitments`.
            if _mine:
                prior["with_artist"] = p.get("with_artist")
                prior["with_venue"] = p.get("with_venue")
                prior["with_time"] = p.get("with_time")
            continue
        out.append({
            "user_id": p["user_id"],
            "name": p["name"],
            "scope": "band",
            "locked": True,
            # Only ever for the person themselves. Band A is told its singer
            # is unavailable, never who with, where, or when -- what it needs
            # is that the night is taken.
            "with_artist": p["with_artist"] if _mine else None,
            "with_venue": p.get("with_venue") if _mine else None,
            "with_time": p.get("with_time") if _mine else None,
            "blackout_start": gd,
            "blackout_end": gd,
            "reason": "",
            "is_self": _mine,
        })
    return out


# ══════════════════════════════════════════════════════════════════════════════
# BAND CALENDAR (2026-10-04)
# ══════════════════════════════════════════════════════════════════════════════
# Replaces the date-range + reason forms above. Members click days on a
# calendar; a click is one row in `member_days_off`, toggled on and off. No
# reason is collected — in practice it was either blank or "Out of Town",
# and it was never shown to anyone making a booking decision.
#
# Scope follows where you clicked, which is also what it means:
#   • your own profile  → artist_id 0, every band you play in ("I'm away")
#   • a band's calendar → that band only ("I'm booked with the other band")
#
# (2026-10-05) Artist-level blackouts have been removed entirely. They hard-
# blocked bookings and pulled the band out of blasts, the digest and hold
# offers — which took the call away from the band, since a four-piece missing
# its drummer is still a trio. Member days are now the only input; the one
# thing still suppressed is an email no possible line-up could accept, and
# that is derived (services/member_availability.everyone_off).

def _member_ids_for_artist(db, artist_id: int):
    """Owner plus every entity_user. Both legs matter: the owning user is on
    artists.user_id and does not necessarily have an entity_users row."""
    rows = db.execute(text("""
        SELECT user_id FROM artists WHERE id = :aid AND user_id IS NOT NULL
        UNION
        SELECT user_id FROM entity_users
        WHERE entity_type = 'artist' AND entity_id = :aid
    """), {"aid": artist_id}).fetchall()
    return [r[0] for r in rows]


@router.get("/api/artists/{artist_id}/calendar")
def get_band_calendar(artist_id: int, start: str = None, end: str = None,
                      user=Depends(get_current_user), db=Depends(get_db)):
    """Everything the band calendar needs for a date window, in one call:
    who is off on which day, and which days the whole band is blocked.

    Shaped as a day → members map rather than a flat list so the grid can
    render straight from it; the month view asks "who is out on the 14th",
    never "when is Jim out".
    """
    check_artist_access(db, artist_id, user.id)
    if not start or not end:
        today = date.today()
        start = start or today.replace(day=1).isoformat()
        end = end or (today + timedelta(days=120)).isoformat()
    s, e = _parse_date(start), _parse_date(end)
    if e < s:
        raise HTTPException(400, "end must not be before start")
    if (e - s).days > 400:
        raise HTTPException(400, "Range too wide — ask for a year or less")

    members = _member_ids_for_artist(db, artist_id)
    if not members:
        return {"days": {}, "members": []}

    # Expanded inline rather than via a helper so the member list and the
    # day rows are guaranteed to come from the same set of ids.
    ph = ",".join(f":m{i}" for i in range(len(members)))
    binds = {f"m{i}": m for i, m in enumerate(members)}
    binds.update({"aid": artist_id, "s": s.isoformat(), "e": e.isoformat()})

    rows = db.execute(text(f"""
        SELECT d.day, d.user_id, d.artist_id,
               COALESCE(NULLIF(TRIM(u.first_name || ' ' || u.last_name), ''), u.email) AS name
        FROM member_days_off d
        JOIN users u ON u.id = d.user_id
        WHERE d.user_id IN ({ph})
          AND (d.artist_id = 0 OR d.artist_id = :aid)
          AND date(d.day) BETWEEN date(:s) AND date(:e)
    """), binds).mappings().all()

    days = {}
    for r in rows:
        key = str(r["day"])[:10]
        entry = days.setdefault(key, [])
        # A member can hold both a global row and a band row for the same
        # day; the calendar should show them once.
        if any(x["user_id"] == r["user_id"] for x in entry):
            continue
        entry.append({
            "user_id": r["user_id"],
            "name": r["name"],
            "scope": "all" if not r["artist_id"] else "band",
            # They clicked the day. `locked` rows below are DERIVED from a
            # booking, and the two cannot be told apart without this -- which
            # the grid needs, because one of them is a person being away and
            # the other is a band being busy (2026-11-18).
            "marked": True,
            "is_self": r["user_id"] == user.id,
        })

    # The bands the VIEWER controls, by name. A commitment with one of these
    # is not a secret from them -- it is their own booking, and naming it is
    # the difference between "JC is away" (wrong) and "Fridays Past is
    # booked" (what happened). Any other band stays nameless.
    _my_band_names = {r[0] for r in db.execute(text("""
        SELECT a.name FROM artists a
        WHERE a.user_id = :u AND a.deleted_at IS NULL
        UNION
        SELECT a.name FROM artists a
        JOIN entity_users e ON e.entity_id = a.id AND e.entity_type = 'artist'
        WHERE e.user_id = :u AND a.deleted_at IS NULL
    """), {"u": user.id}).fetchall()}

    # Members already playing with another band that night. Derived, so it is
    # merged in after the clicked days rather than stored alongside them.
    for day, people in _other_band_commitments(db, artist_id, s.isoformat(), e.isoformat()).items():
        entry = days.setdefault(day, [])
        for p in people:
            prior = next((x for x in entry if x["user_id"] == p["user_id"]), None)
            if prior:
                # `locked`, not a "gig" scope: the UI only needs to know this
                # entry cannot be cleared by un-clicking. Naming the cause in
                # the payload would tell band B exactly what we decided not to
                # show it, to anyone who opens the network tab.
                #
                # `marked` stays True here: this person clicked the day AS
                # WELL, so they really are away and the square is the right
                # mark -- it is not merely the other band being busy.
                prior["locked"] = True
                continue
            _mine = p["user_id"] == user.id
            entry.append({
                "user_id": p["user_id"],
                "name": p["name"],
                "locked": True,
                "marked": False,
                # The band it is, for the VIEWER's own row only, and only
                # when the viewer controls that band -- which is the whole
                # test of whether this is a secret. The owner, looking at
                # Fifty Proof's calendar: *"i see red JC in lower left
                # corner, which is there because Fridays Past has a gig
                # booked, not that JC is unavailable, so this is confusing...
                # it should show 'Fridays Past - Booked', since I know I'm in
                # that band!"* Band B's members still get a bare `locked`
                # with no cause, which is the rule above.
                "with_artist": (p.get("with_artist")
                                if (_mine and p.get("with_artist") in _my_band_names)
                                else None),
                "is_self": _mine,
            })

    # This band's own bookings, for the BOOKED badges on the grid. Scoped to
    # :aid and nothing else — the member page shows a member every band they
    # are committed to, but this calendar must never name another band's gig,
    # which is the whole reason cross-band conflicts arrive here as a bare
    # `locked` with no cause attached.
    #
    # No artist_name in the payload: it would be this band on every row, and
    # the useful half on this screen is the venue. The grid labels a badge with
    # whichever of the two it is given.
    #
    # Gigs booked outside GigsFill count the same — artists do record them, and
    # a night the band is playing should not read as free here either.
    gigs = {}
    for r in db.execute(text(f"""
        SELECT date(g.date) AS day, v.venue_name AS venue_name
        FROM gig_slots gs
        JOIN gigs g ON g.id = gs.gig_id
        LEFT JOIN venues v ON v.id = g.venue_id
        WHERE gs.artist_id = :aid AND gs.status IN {_COMMITTED}
          AND date(g.date) BETWEEN date(:s) AND date(:e)

        UNION

        SELECT date(x.date) AS day, x.venue_name AS venue_name
        FROM artist_external_gigs x
        WHERE x.artist_id = :aid
          AND date(x.date) BETWEEN date(:s) AND date(:e)
        ORDER BY 1
    """), {"aid": artist_id, "s": s.isoformat(), "e": e.isoformat()}).mappings().all():
        gigs.setdefault(str(r["day"])[:10], []).append({"venue_name": r["venue_name"]})

    # The viewer's OWN rows across every band they play in, not just this one.
    # The grid above is deliberately scoped to this band — it is this band's
    # calendar — but the day panel offers the same per-band choice as their
    # profile calendar, and ticking boxes from a view that cannot see the other
    # bands' rows would silently drop them. "all" is the global row; a list is
    # the exact set of bands holding that day.
    my_scope = {}
    for r in db.execute(text("""
        SELECT date(day) AS d, artist_id FROM member_days_off
        WHERE user_id = :u AND date(day) BETWEEN date(:s) AND date(:e)
    """), {"u": user.id, "s": s.isoformat(), "e": e.isoformat()}).mappings().all():
        k = str(r["d"])[:10]
        if not r["artist_id"]:
            my_scope[k] = "all"
        elif my_scope.get(k) != "all":
            my_scope.setdefault(k, []).append(r["artist_id"])

    # (2026-10-05) Artist-level blackouts are gone; nothing reports or sets
    # band-wide blocks any more. What a band is unavailable for is derived
    # from its members — see services/member_availability.py.
    roster = db.execute(text(f"""
        SELECT u.id,
               COALESCE(NULLIF(TRIM(u.first_name || ' ' || u.last_name), ''), u.email) AS name
        FROM users u WHERE u.id IN ({ph})
    """), binds).mappings().all()

    # The viewer's own bands, so the day panel can offer "just this band" or
    # "all my bands". A click here defaults to this band only, while a click on
    # their profile calendar means every band — an asymmetry that was invisible
    # until you noticed the day had not changed somewhere else.
    my_bands = db.execute(text("""
        SELECT a.id, a.name FROM artists a
        WHERE a.user_id = :u AND a.deleted_at IS NULL
        UNION
        SELECT a.id, a.name FROM artists a
        JOIN entity_users e ON e.entity_id = a.id AND e.entity_type = 'artist'
        WHERE e.user_id = :u AND a.deleted_at IS NULL
        ORDER BY 2
    """), {"u": user.id}).mappings().all()

    return {
        "days": days,
        "members": [{"user_id": r["id"], "name": r["name"],
                     "is_self": r["id"] == user.id} for r in roster],
        "my_bands": [{"id": b["id"], "name": b["name"]} for b in my_bands],
        "my_scope": my_scope,
        "gigs": gigs,
        "artist_id": artist_id,
    }


def _reject_past(day_iso: str):
    """A day that has gone cannot be marked or cleared.

    The grid stopped offering past days on 2026-10-05, but the endpoints are
    the actual rule: nothing reads a past row — every query filters
    `>= today` — so writing one is work that disappears, and clearing one
    changes nothing. Keeping the check here means the UI is a convenience
    rather than the enforcement.
    """
    if _parse_date(day_iso) < date.today():
        raise HTTPException(400, "That day has already passed.")


def _recheck_availability(db, user_id: int, days):
    """Standing "we can play that date" answers this mark may have invalidated.

    Thin on purpose: the rule lives in
    `services/member_availability.recheck_standing_availability`, so the three
    doors that write `member_days_off` cannot each grow their own version of
    it. The service already swallows per-row failures; this catches the import
    and anything above it, because a day off is the member's own record and
    saving it must never depend on the notification layer.
    """
    try:
        from backend.services.member_availability import (
            recheck_standing_availability)
        return recheck_standing_availability(db, user_id, days)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("[AVAIL] recheck_standing_availability failed "
                       "user=%s days=%s: %s", user_id, days, e, exc_info=True)
        return {"withdrawn": [], "warned": []}


def _toggle_day(db, user_id: int, artist_id: int, day: str, mark_scope=None):
    """Toggle a day, acting on whatever is actually making it unavailable.

    The subtlety is scope. A day marked from someone's profile is stored once
    with artist_id 0 and shows on every band's calendar, while a day narrowed
    to particular bands is stored one row per band.

    A click does what it looks like it does, in one click. Because a fresh mark
    covers every band, clearing one covers every band too: the day goes away
    wherever it was showing. Converting the global row into rows for the
    member's other bands was the earlier behavior, and it is what left days
    held by a global row AND a band row at once — so the screen still said
    "off" after the click meant to clear it, which read as having to click
    twice. Narrowing a day to some bands is now only ever a deliberate choice
    in the day panel (`set_day_scope`), never a side effect of clearing.

    Invariant, shared with `set_day_scope`: a day is held by EITHER one global
    row OR some band rows, never both. A global row already covers every band,
    so a band row beside it says nothing and only creates a second thing to
    clear.
    """
    _reject_past(day)
    d = _parse_date(day).isoformat()

    def _row(scope):
        return db.execute(text("""
            SELECT id FROM member_days_off
            WHERE user_id = :u AND artist_id = :a AND date(day) = date(:d)
        """), {"u": user_id, "a": scope, "d": d}).first()

    def _any_row():
        return db.execute(text("""
            SELECT id FROM member_days_off
            WHERE user_id = :u AND date(day) = date(:d)
        """), {"u": user_id, "d": d}).first()

    def _clear_day():
        """Every row for the day, whatever its scope.

        One statement rather than deleting the rows we happened to look at, so
        a day left in the old mixed state still clears on a single click.
        """
        db.execute(text("""
            DELETE FROM member_days_off
            WHERE user_id = :u AND date(day) = date(:d)
        """), {"u": user_id, "d": d})

    def _touch_reminder():
        db.execute(text("""
            INSERT INTO availability_reminders (user_id, send_count) VALUES (:u, 0)
            ON CONFLICT(user_id) DO UPDATE SET send_count = 0
        """), {"u": user_id})

    # "Already off" means off on the screen that was clicked. A band calendar
    # shows this band's rows and the global one; the member's own calendar
    # shows every band's, so there any row at all counts — otherwise clicking
    # a day that reads as off would mark it harder instead of clearing it.
    marked = _any_row() if artist_id == 0 else (_row(artist_id) or _row(0))

    if marked:
        _clear_day()
        _touch_reminder()
        db.commit()
        return False

    # A fresh mark defaults to EVERY band (artist_id 0), wherever it was made.
    # Being unavailable is almost always about the person, not one band, and
    # having the band calendar default to band-only made the two screens mean
    # different things for the same click. Narrowing to one band is a deliberate
    # choice in the day panel. `mark_scope` carries that; it is not the same as
    # `artist_id`, which still says which calendar the click came from and so
    # which band a *clear* should free up.
    _scope = artist_id if mark_scope is None else mark_scope
    if _scope == 0:
        # Holds the invariant in the docstring. Marking "every band" over a day
        # already narrowed to one band must not leave that band's row behind,
        # or clearing it later takes two clicks again.
        _clear_day()
    db.execute(text("""
        INSERT INTO member_days_off (user_id, artist_id, day) VALUES (:u, :a, :d)
    """), {"u": user_id, "a": _scope, "d": d})
    # They engaged, so the unanswered-reminder counter starts over; otherwise a
    # member who ignored five emails then finally updated would be silenced
    # after one more lapse.
    _touch_reminder()
    db.commit()
    # 2026-11-21: the band overrides a standing "we can play that date".
    # AFTER the commit, because the recheck reads `member_days_off` back to
    # work out which bands this mark covers -- see
    # services/member_availability.recheck_standing_availability. Only on the
    # MARK path: clearing a day frees people up and has nothing to withdraw.
    _recheck_availability(db, user_id, [d])
    return True


@router.post("/api/artists/{artist_id}/days-off/toggle")
def toggle_band_day_off(artist_id: int, payload: dict,
                        user=Depends(get_current_user), db=Depends(get_db)):
    """Mark yourself off. Any member of the band may do this for themselves —
    it is a soft signal, not a block.

    Despite the endpoint being per-artist, a fresh mark covers EVERY band the
    member plays in (`mark_scope=0`), the same as a click on their own profile
    calendar. `artist_id` says which calendar the click came from, not what the
    mark is limited to. Narrowing is done from the day panel."""
    if user.id not in _member_ids_for_artist(db, artist_id):
        raise HTTPException(403, "You are not a member of this artist")
    # mark_scope=0: a new mark covers every band this member plays in, the
    # same as a click on their own profile calendar. They can narrow it to this
    # band from the day panel.
    on = _toggle_day(db, user.id, artist_id, payload.get("day"), mark_scope=0)
    return {"day": str(payload.get("day"))[:10], "off": on, "scope": "all" if on else None}


@router.post("/api/me/days-off/toggle")
def toggle_my_day_off(payload: dict,
                      user=Depends(get_current_user), db=Depends(get_db)):
    """Mark yourself off across every band you play in."""
    on = _toggle_day(db, user.id, 0, payload.get("day"))
    return {"day": str(payload.get("day"))[:10], "off": on, "scope": "all"}


@router.get("/api/me/days-off")
def get_my_days_off(start: str = None, end: str = None,
                    user=Depends(get_current_user), db=Depends(get_db)):
    """The personal calendar: the user's own days, both global and per-band,
    so they can see where each one applies."""
    if not start or not end:
        today = date.today()
        start = start or today.replace(day=1).isoformat()
        end = end or (today + timedelta(days=365)).isoformat()
    s, e = _parse_date(start), _parse_date(end)
    if e < s:
        raise HTTPException(400, "end must not be before start")

    rows = db.execute(text("""
        SELECT d.day, d.artist_id, a.name AS artist_name
        FROM member_days_off d
        LEFT JOIN artists a ON a.id = d.artist_id
        WHERE d.user_id = :u AND date(d.day) BETWEEN date(:s) AND date(:e)
    """), {"u": user.id, "s": s.isoformat(), "e": e.isoformat()}).mappings().all()

    days = {}
    for r in rows:
        key = str(r["day"])[:10]
        days.setdefault(key, []).append({
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"] if r["artist_id"] else None,
            "scope": "all" if not r["artist_id"] else "band",
        })
    # Gigs this person is committed to, across every band they play in.
    # Their own calendar is the only place both halves of the picture meet:
    # band A's calendar shows the gig, band B's shows them as unavailable, and
    # neither says why. Here it reads "booked with A, out for B".
    # Both kinds of commitment. A gig booked outside GigsFill blocks the night
    # exactly as firmly as one booked through it, and artists do record them —
    # leaving them out would show a member as free on a night they are playing.
    gig_rows = db.execute(text(f"""
        SELECT date(g.date) AS day, a.id AS artist_id, a.name AS artist_name,
               v.venue_name AS venue_name
        FROM gig_slots gs
        JOIN gigs g ON g.id = gs.gig_id
        JOIN artists a ON a.id = gs.artist_id AND a.deleted_at IS NULL
        LEFT JOIN venues v ON v.id = g.venue_id
        WHERE gs.status IN {_COMMITTED}
          AND date(g.date) BETWEEN date(:s) AND date(:e)
          AND a.id IN (
            SELECT id FROM artists WHERE user_id = :u AND deleted_at IS NULL
            UNION
            SELECT e.entity_id FROM entity_users e
            WHERE e.entity_type = 'artist' AND e.user_id = :u
          )

        UNION ALL

        SELECT date(x.date) AS day, a.id AS artist_id, a.name AS artist_name,
               x.venue_name AS venue_name
        FROM artist_external_gigs x
        JOIN artists a ON a.id = x.artist_id AND a.deleted_at IS NULL
        WHERE date(x.date) BETWEEN date(:s) AND date(:e)
          AND a.id IN (
            SELECT id FROM artists WHERE user_id = :u AND deleted_at IS NULL
            UNION
            SELECT e.entity_id FROM entity_users e
            WHERE e.entity_type = 'artist' AND e.user_id = :u
          )
        ORDER BY 1
    """), {"u": user.id, "s": s.isoformat(), "e": e.isoformat()}).mappings().all()
    gigs = {}
    for r in gig_rows:
        key = str(r["day"])[:10]
        bucket = gigs.setdefault(key, [])
        if any(x["artist_id"] == r["artist_id"] for x in bucket):
            continue                       # one entry per band per day
        bucket.append({"artist_id": r["artist_id"],
                       "artist_name": r["artist_name"],
                       "venue_name": r["venue_name"]})

    # The bands this person plays in, so the calendar can offer "which of
    # these?" rather than only "all" or an opaque "1 band".
    bands = db.execute(text("""
        SELECT a.id, a.name FROM artists a
        WHERE a.user_id = :u AND a.deleted_at IS NULL
        UNION
        SELECT a.id, a.name FROM artists a
        JOIN entity_users e ON e.entity_id = a.id AND e.entity_type = 'artist'
        WHERE e.user_id = :u AND a.deleted_at IS NULL
        ORDER BY 2
    """), {"u": user.id}).mappings().all()
    return {"days": days, "gigs": gigs,
            "bands": [{"id": b["id"], "name": b["name"]} for b in bands]}




@router.get("/api/availability/all-clear", include_in_schema=False)
def availability_all_clear(token: str = "", db=Depends(get_db)):
    """One-click "I'm free, stop reminding me" from the weekly email.

    Deliberately unauthenticated: it is reached from an email client, often on
    a phone that is not logged in, and forcing a login would make the quick
    answer the slow one. Safety comes from the token — signed, its own salt,
    60-day expiry — so it cannot be forged or guessed, and the worst a leaked
    link can do is silence one person's reminder for a month.
    """
    from fastapi.responses import HTMLResponse
    from backend.services.availability_reminder import read_ack_token, record_ack
    from backend.db import get_db_connection

    # Three outcomes, three headings. A failed save is not an invalid link, and
    # telling someone their good link is bad sends them hunting for a problem
    # that is ours.
    uid = read_ack_token(token)
    if not uid:
        heading = "Link not valid"
        body = ("This link has expired or was altered. Open your availability "
                "calendar to update it directly.")
    else:
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            record_ack(cur, uid)
            conn.commit()
            heading = "All clear"
            body = ("Thanks — we'll leave you alone for a month. Your band "
                    "will see you as available until you mark days off.")
        except Exception:
            logger.exception("all-clear ack failed for uid=%s", uid)
            heading = "Couldn't save that"
            body = ("Your link was fine, but we couldn't record it. Open your "
                    "availability calendar and mark your days there instead.")

    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Availability — GigsFill</title></head>
<body style="margin:0;background:#f8f9fa;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
<div style="max-width:520px;margin:48px auto;background:#fff;border-radius:8px;
     box-shadow:0 1px 3px rgba(0,0,0,0.08);padding:32px 40px;">
  <img src="/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40"
       style="display:block;border:0;margin-bottom:24px;">
  <h1 style="margin:0 0 12px;font-size:20px;color:{'#1d4ed8' if heading == 'All clear' else '#b45309'};">
    {heading}</h1>
  <p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#4b5563;">{body}</p>
  <a href="/app/user-profile.html?tab=availability"
     style="display:inline-block;padding:12px 24px;background:#1d4ed8;color:#fff;
            border-radius:6px;text-decoration:none;font-size:15px;font-weight:600;">
    Open my calendar</a>
</div></body></html>""")


# How far a "repeat weekly" reaches, in months. The member chooses; this is
# the default and the ceiling.
#
# Three rather than twelve, because a year of one weekday is ~53 marks and a
# member who cannot play weeknights would carpet every calendar they are on
# with something their bandmates already know. Three months is still worth
# having for the case this is actually for — a standing commitment the band
# cannot infer, like teaching every Tuesday — and the weekly reminder already
# nudges a member when their coverage runs short, which is the machinery for
# rolling it forward. (2026-10-05)
REPEAT_MONTHS_DEFAULT = 3
REPEAT_MONTHS_MAX = 12


def _repeat_window(start, months):
    """Same-weekday dates from `start`, for `months` months.

    Counted in whole weeks rather than by walking dates, so a daylight-saving
    change cannot shift the weekday out from under it.
    """
    try:
        m = int(months)
    except (TypeError, ValueError):
        m = REPEAT_MONTHS_DEFAULT
    m = max(1, min(REPEAT_MONTHS_MAX, m))
    weeks = int(m * 4.345)
    return [(start + timedelta(weeks=w)).isoformat() for w in range(weeks + 1)], m


@router.get("/api/me/days-off/weekday")
def list_weekday_occurrences(day: str, months: int = REPEAT_MONTHS_DEFAULT,
                             user=Depends(get_current_user), db=Depends(get_db)):
    """Every same-weekday date for the next year, each with its current state.

    The grid only ever holds a month or two, so the page cannot see whether a
    given Wednesday a year out is marked. Without that, a "repeat weekly"
    control has to act blind — which is how the first version of this could
    clear a Wednesday the member had deliberately marked months ago for an
    unrelated reason. (2026-10-05)
    """
    _reject_past(day)
    start = _parse_date(day)
    dates, months = _repeat_window(start, months)

    marked = {str(r[0])[:10] for r in db.execute(text("""
        SELECT DISTINCT date(day) FROM member_days_off
        WHERE user_id = :u AND date(day) BETWEEN date(:a) AND date(:b)
    """), {"u": user.id, "a": dates[0], "b": dates[-1]}).fetchall()}

    return {
        "weekday": start.strftime("%A"),
        "months": months,
        "max_months": REPEAT_MONTHS_MAX,
        "dates": [{"date": d, "marked": d in marked} for d in dates],
    }


@router.post("/api/me/days-off/weekday")
def set_weekday_occurrences(payload: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """Apply an exact set of same-weekday dates.

    `dates` is the complete list that should end up marked, out of the ones
    this weekday offers in the window. Anything of that weekday inside the
    window and not in the list is cleared; **nothing outside that weekday or
    that window is touched**, which is the whole point — a blanket "clear
    every Wednesday" took days the member had chosen one at a time.
    """
    day = (payload or {}).get("day")
    if not day:
        raise HTTPException(400, "day required")
    _reject_past(day)
    start = _parse_date(day)
    # The window has to be the one the member was looking at, or saving would
    # clear dates they were never shown.
    window, _months = _repeat_window(start, (payload or {}).get("months"))
    window_set = set(window)

    wanted = {str(d)[:10] for d in (payload or {}).get("dates") or []}
    # Only dates this call is entitled to touch, so a crafted payload cannot
    # reach a Tuesday or next decade.
    wanted &= window_set
    today = date.today().isoformat()
    wanted = {d for d in wanted if d >= today}

    # Scope follows the launching day, as a single click does.
    rows = db.execute(text("""
        SELECT artist_id FROM member_days_off
        WHERE user_id = :u AND date(day) = date(:d)
    """), {"u": user.id, "d": start.isoformat()}).fetchall()
    scopes = [r[0] for r in rows] or [0]
    if 0 in scopes:
        scopes = [0]

    added = removed = 0
    added_days = []
    for d in window:
        if d < today:
            continue
        present = db.execute(text("""
            SELECT 1 FROM member_days_off
            WHERE user_id = :u AND date(day) = date(:d) LIMIT 1
        """), {"u": user.id, "d": d}).first() is not None
        if d in wanted and not present:
            for sc in scopes:
                db.execute(text("""
                    INSERT OR IGNORE INTO member_days_off (user_id, artist_id, day)
                    VALUES (:u, :a, :d)
                """), {"u": user.id, "a": sc, "d": d})
            added += 1
            added_days.append(d)
        elif d not in wanted and present:
            db.execute(text("""
                DELETE FROM member_days_off
                WHERE user_id = :u AND date(day) = date(:d)
            """), {"u": user.id, "d": d})
            removed += 1

    db.execute(text("""
        INSERT INTO availability_reminders (user_id, send_count) VALUES (:u, 0)
        ON CONFLICT(user_id) DO UPDATE SET send_count = 0
    """), {"u": user.id})
    db.commit()
    # Every day this call newly marked -- a "repeat weekly" can cover a year,
    # and a standing availability on any of those Wednesdays is just as stale
    # as one a single click would have hit.
    _recheck_availability(db, user.id, added_days)
    return {"ok": True, "weekday": start.strftime("%A"),
            "added": added, "removed": removed, "marked": len(wanted)}


@router.post("/api/me/days-off/scope")
def set_day_scope(payload: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """Choose which bands a day off applies to.

    A member in several bands was shown "all bands" or an opaque "1 band" with
    no way to change it from their own calendar — the only route to a
    per-band day was to go to that band's calendar and click there.

    `bands` is either the string "all" or a list of artist ids. An empty list
    clears the day entirely, which is the same as un-marking it, so the
    calendar does not need a separate delete for this path.

    Rewrites the day rather than diffing: a day has at most one row per band,
    the set is tiny, and a diff would have to reason about the "all" row
    shadowing per-band rows, which is exactly where the earlier scope bug came
    from.
    """
    day = (payload or {}).get("day")
    if not day:
        raise HTTPException(400, "day required")
    _reject_past(day)
    d = _parse_date(day).isoformat()
    bands = (payload or {}).get("bands")

    mine = {b[0] for b in db.execute(text("""
        SELECT a.id FROM artists a WHERE a.user_id = :u AND a.deleted_at IS NULL
        UNION
        SELECT a.id FROM artists a
        JOIN entity_users e ON e.entity_id = a.id AND e.entity_type = 'artist'
        WHERE e.user_id = :u AND a.deleted_at IS NULL
    """), {"u": user.id}).fetchall()}

    db.execute(text("""
        DELETE FROM member_days_off WHERE user_id = :u AND date(day) = date(:d)
    """), {"u": user.id, "d": d})

    if bands == "all":
        db.execute(text("""
            INSERT INTO member_days_off (user_id, artist_id, day) VALUES (:u, 0, :d)
        """), {"u": user.id, "d": d})
        scope = "all"
    else:
        ids = [int(b) for b in (bands or []) if str(b).strip().isdigit()]
        # Silently ignoring an id they are not in would hide a real mistake;
        # refusing is clearer than storing a row that shows up nowhere.
        bad = [i for i in ids if i not in mine]
        if bad:
            raise HTTPException(403, "You are not a member of that artist")
        for i in ids:
            db.execute(text("""
                INSERT OR IGNORE INTO member_days_off (user_id, artist_id, day)
                VALUES (:u, :a, :d)
            """), {"u": user.id, "a": i, "d": d})
        # Every band selected is the same thing as "all", and storing it that
        # way keeps it correct when they later join another band.
        if ids and set(ids) == mine:
            db.execute(text("""
                DELETE FROM member_days_off WHERE user_id = :u AND date(day) = date(:d)
            """), {"u": user.id, "d": d})
            db.execute(text("""
                INSERT INTO member_days_off (user_id, artist_id, day) VALUES (:u, 0, :d)
            """), {"u": user.id, "d": d})
            scope = "all"
        else:
            scope = "band" if ids else "none"
    db.commit()
    # Widening a day from one band to several (or to "all") brings bands under
    # it that were not covered a moment ago, so this door needs the recheck as
    # much as a fresh click does. Narrowing cannot make a band newly off, and
    # the recheck is a no-op for a band whose row this call removed.
    _recheck_availability(db, user.id, [d])
    return {"ok": True, "day": d, "scope": scope}
