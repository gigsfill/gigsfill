"""One answer to "has this night happened yet?", for every caller.

`gigs.date`, `gig_slots`' times and `artist_external_gigs.date` are
**venue-local naive** text. This droplet runs UTC, 5-8 hours AHEAD of
every US venue, so SQLite's `date('now')` is the wrong question for part
of every single day: from about 4pm Pacific the UTC date has already
rolled over. Comparing a venue-local date against it is wrong for those
hours, and the two directions fail differently:

  * `g.date >= date('now')` is UNDER-inclusive -- it drops the gigs dated
    *tonight local*. Nothing is shown and nothing says anything is
    missing. This is the expensive one.
  * `g.date < date('now')` is OVER-inclusive -- it counts a night still
    in progress as already played. That is how review eligibility could
    arrive before the set finished.

The rule (CLAUDE.md, "three clocks"): compute the date against a real
timezone in Python and BIND it; never ask SQL for the time. Which date
depends on whose rows they are:

  * **one venue** -> that venue's own today. `VenueClock.today(venue_id)`.
  * **many venues** -> there is no single date to bind. Widen the SQL
    bound by a day with `utc_floor` / `utc_ceiling` -- over-inclusive on
    purpose, since no US zone is more than a day behind UTC -- and then
    drop what is genuinely past for ITS OWN venue with `keep_upcoming` /
    `keep_past`. A widened bound alone is not a fix; it is half of one.
  * **a platform-wide roll-up** (an admin count across every venue, where
    no single venue's clock is meaningful) -> `platform_today`, the
    existing helper. Do not narrow those per venue; the number is a
    number, not a venue's night.

The zone itself is resolved through `utils.venue_zone_name`, the one
place that owns the order (column, then state, then nothing), so this
module cannot drift from `get_venue_timezone_str` or
`payout_scheduler.venue_today`. Rows are read with `row[key]`, which
works for a `sqlite3.Row`, a SQLAlchemy mappings row and a plain tuple
alike -- the raw-cursor callers here select positionally.
"""
import logging
from datetime import datetime as _dt, timedelta as _td

logger = logging.getLogger("gigsfill.venue_clock")

#: How far to widen a bound that spans venues. One day covers every US
#: zone (UTC-4 to UTC-10) with room to spare, and the direction is chosen
#: deliberately: an over-inclusive bound hands a stale row to a filter
#: that then drops it, while an under-inclusive one loses the row before
#: anything can look at it.
SLACK_DAYS = 1


def utc_floor(days_back: int = SLACK_DAYS) -> str:
    """A lower bound to BIND in place of `date('now')`, widened.

    Deliberately NOT the venue's date: this is for queries whose rows
    span venues, where the narrowing happens afterwards per row.
    """
    return (_dt.utcnow() - _td(days=int(days_back))).strftime("%Y-%m-%d")


def utc_ceiling(days_ahead: int, slack: int = SLACK_DAYS) -> str:
    """An upper bound to BIND in place of `date('now', '+N days')`."""
    return (_dt.utcnow() + _td(days=int(days_ahead) + int(slack))
            ).strftime("%Y-%m-%d")


def earliest_us_today(now=None) -> str:
    """The earliest local date anywhere in the US, as 'YYYY-MM-DD'.

    For the one query shape that cannot be narrowed row by row: an
    aggregate, where the date predicate runs BEFORE a `GROUP BY` and the
    grouped output can no longer tell which underlying row was stale.
    `artists.py`'s "venues this act has played" card list is that shape.

    Hawaii (UTC-10) is the furthest behind of the zones in
    `US_STATE_TIMEZONES`, so a gig dated before Honolulu's today is past
    for every US venue without exception. The error that leaves is
    UNDER-inclusive -- a venue whose night finished a few hours ago may
    not appear until Hawaii agrees -- and that is the direction chosen on
    purpose: a public "venues played" list arriving a few hours late is
    nothing, while listing a venue whose night is still in progress is a
    false claim about the act.
    """
    from datetime import timezone as _tzm
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Pacific/Honolulu")
    except Exception:
        return (_dt.utcnow() - _td(days=1)).strftime("%Y-%m-%d")
    base = now or _dt.now(_tzm.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=_tzm.utc)
    return base.astimezone(zone).strftime("%Y-%m-%d")


class VenueClock:
    """Each venue's today, resolved once however many rows ask for it.

    A digest can carry sixty gigs across a dozen venues; resolving the
    zone per row would be a dozen lookups repeated sixty times. Build one
    of these per query and let it cache.

    Takes either a SQLAlchemy session (`db=`) or a raw sqlite connection
    (`conn=`) -- read-only in both cases. It deliberately does NOT use
    `utils.get_venue_timezone_str`, which persists what it derives and
    commits: opening or committing a transaction inside a read path is
    what caused the "database is locked" interleaving that silently
    swallowed an artist's warning (CLAUDE.md, `_claim_once`).
    """

    def __init__(self, db=None, conn=None, now=None):
        if db is None and conn is None:
            raise ValueError("VenueClock needs a session or a connection")
        self._db = db
        self._conn = conn
        self._now = now
        self._by_venue = {}
        self._by_state = {}

    # ── the clock ────────────────────────────────────────────────────────
    def _instant(self, zone):
        if self._now is not None:
            now = self._now
            if now.tzinfo is None:
                from datetime import timezone as _tzm
                now = now.replace(tzinfo=_tzm.utc)
            return now.astimezone(zone)
        return _dt.now(zone)

    def _date_in(self, zone_name):
        """Today in `zone_name`, or the widened UTC fallback.

        The fallback goes BACKWARDS a day for the reason in the module
        docstring: an unreadable timezone must not make a night that has
        not happened look past.
        """
        if not zone_name:
            return (_dt.utcnow() - _td(days=1)).date()
        try:
            from zoneinfo import ZoneInfo
            return self._instant(ZoneInfo(zone_name)).date()
        except Exception as e:
            logger.warning("venue_clock: unreadable zone %r (%s); "
                           "falling back to UTC-1", zone_name, e)
            return (_dt.utcnow() - _td(days=1)).date()

    def _venue_row(self, venue_id):
        if self._db is not None:
            from sqlalchemy import text
            r = self._db.execute(
                text("SELECT timezone, state FROM venues WHERE id = :v"),
                {"v": int(venue_id)}).mappings().first()
            return (r["timezone"], r["state"]) if r else (None, None)
        r = self._conn.execute(
            "SELECT timezone, state FROM venues WHERE id = ?",
            (int(venue_id),)).fetchone()
        return (r[0], r[1]) if r else (None, None)

    def today(self, venue_id):
        """Today's date in THIS venue's timezone, as a `date`."""
        key = int(venue_id)
        if key not in self._by_venue:
            from backend.utils import venue_zone_name
            try:
                tz, state = self._venue_row(key)
                zone = venue_zone_name(tz, state)
            except Exception as e:
                logger.warning("venue_clock: venue %s unreadable (%s)", key, e)
                zone = None
            self._by_venue[key] = self._date_in(zone)
        return self._by_venue[key]

    def wall_time(self, venue_id):
        """The time of day at this venue right now, as 'HH:MM'.

        For the one question a date alone cannot answer: has tonight's set
        STARTED. `gig_slots`/`gigs` start times are venue-local naive, so
        comparing one against SQLite's `time('now')` is a flat 5-8 hour
        error every hour of every day -- a 19:00 set reads as under way at
        about 11am local. Not cached: unlike a date, this changes while a
        single query's rows are being walked, and a cached one would be
        wrong by however long the loop takes.
        """
        from backend.utils import venue_zone_name
        try:
            tz, state = self._venue_row(int(venue_id))
            zone_name = venue_zone_name(tz, state)
        except Exception as e:
            logger.warning("venue_clock: venue %s unreadable (%s)",
                           venue_id, e)
            zone_name = None
        if not zone_name:
            # No zone: answer with a time no set has reached, so a caller
            # asking "has it started" hears NO. Same direction as
            # `_date_in`'s fallback -- never make an unplayed night look
            # played.
            return "00:00"
        try:
            from zoneinfo import ZoneInfo
            return self._instant(ZoneInfo(zone_name)).strftime("%H:%M")
        except Exception as e:
            logger.warning("venue_clock: unreadable zone %r (%s)",
                           zone_name, e)
            return "00:00"

    def today_for_state(self, state):
        """Today in a US state's zone, for rows with no venue row at all.

        `artist_external_gigs` is the case: a gig the act played somewhere
        GigsFill does not know, which carries a state string and no
        `venue_id`.
        """
        key = (str(state or "")).strip().upper()
        if key not in self._by_state:
            from backend.utils import venue_zone_name
            self._by_state[key] = self._date_in(venue_zone_name(None, key))
        return self._by_state[key]

    # ── asking about one row ─────────────────────────────────────────────
    def _today_for(self, row, venue_key, state_key):
        if venue_key is not None:
            try:
                vid = row[venue_key]
            except Exception:
                vid = None
            if vid is not None:
                return self.today(vid)
        if state_key is not None:
            try:
                return self.today_for_state(row[state_key])
            except Exception:
                pass
        # Nothing to resolve by. Widen rather than narrow.
        return (_dt.utcnow() - _td(days=1)).date()

    def is_upcoming(self, row, date_key, venue_key=None, state_key=None):
        """True when the row's date is today-or-later for its own venue."""
        try:
            d = str(row[date_key] or "")[:10]
        except Exception:
            return True          # unreadable: keep it, do not silently drop
        if not d:
            return True
        return d >= self._today_for(row, venue_key, state_key).isoformat()

    # ── asking about many ────────────────────────────────────────────────
    def keep_upcoming(self, rows, date_key, venue_key=None, state_key=None):
        """The rows whose date has not passed in their own venue's zone."""
        return [r for r in rows
                if self.is_upcoming(r, date_key, venue_key, state_key)]

    def keep_past(self, rows, date_key, venue_key=None, state_key=None):
        """The rows whose date HAS passed in their own venue's zone.

        Not the complement of a bug: a night dated today local has not
        been played yet, whichever side is asking.
        """
        return [r for r in rows
                if not self.is_upcoming(r, date_key, venue_key, state_key)]
