"""Venue-fired gig reminders, and the artist's way of stopping them.

**Why this exists.** Open gigs already generate three automatic emails —
`venue_open_gig_4w`, `_2w`, `_1w` — plus a cancellation blast and a daily
digest. What a venue could not do was send one *now*: the only manual
blast fires immediately after bulk gig creation and never again, and the
calendar bubble tells venues to "check Email Center to blast this gig",
which the Email Center cannot do. This closes that.

**Why an artist can stop it.** Letting a venue send on demand only works
if the recipient can get out of it, and the global per-type opt-out in
`email_preferences` is too blunt: switching off open-gig mail to escape
one Tuesday costs the artist every other gig in town. `gig_artist_declines`
is per gig. It is honoured by every path that emails about a gig, because
honouring it in only some of them would make the button a lie.

**Why there is a cooldown.** "Send whenever you like" and a shared sending
domain do not mix. The cost of annoying artists is not the annoyance — it
is that spam complaints land on the domain that also carries booking
confirmations, contracts and payout notices. The existing `4/minute` limit
on the batch blast is keyed on remote IP (`rate_limiter.py`), which is 240
an hour and doubles with a second person on a second connection; it is a
flood guard, not a frequency cap.

The two audiences get very different limits on purpose. Preferred artists
have an existing relationship with the venue and have opted into hearing
from them, so a short gap is enough. Everyone within radius has not: they
are being contacted because of where they live. A venue that has already
asked every artist in twenty miles and got nothing does not need to ask
again — they need to change the pay or the date, which is what the decline
count is there to tell them.
"""

import logging
from datetime import datetime, timedelta

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import text

logger = logging.getLogger("gigsfill.gig_reminders")

# Hours a venue must wait before reminding the same audience about the same
# gig again.
PREFERRED_COOLDOWN_HOURS = 48
RADIUS_COOLDOWN_HOURS = 24 * 7

# How long after one cancellation blast before the same gig may blast
# again. Deliberately a cooldown rather than the once-ever dedupe the
# other `gig_email_log` keys use: a gig that re-opens three weeks later
# because a second artist pulled out is genuine news and the room still
# needs filling. Two cancellations on the same Saturday are not — the
# second mail says exactly what the first one said, to the same list.
CANCELLATION_COOLDOWN_HOURS = 24

# How long a Book / Not available link in an email stays good. Longer than
# any reasonable gig lead time would let someone decline a gig from an email
# about a different night months earlier; shorter and the links in a
# four-week-out reminder expire before the gig does.
RESPONSE_TOKEN_MAX_AGE = 60 * 60 * 24 * 120

NOTIFICATION_TYPE = "venue_gig_reminder"

_SALT = "gig-response"


def _serializer():
    from backend.utils import signing_keys
    return URLSafeTimedSerializer(signing_keys()[0], salt=_SALT)


def sign_response_token(gig_id: int, artist_id: int, user_id: int) -> str:
    """A link in an email has to carry who it is for; the recipient is not
    logged in when they click it."""
    return _serializer().dumps({"g": int(gig_id), "a": int(artist_id),
                                "u": int(user_id)})


def read_response_token(token: str) -> dict:
    """Verify against the previous signing key too — these live in mail
    already sent, so a key rotation must not break them."""
    from backend.utils import loads_rotating
    return loads_rotating(_SALT, token, RESPONSE_TOKEN_MAX_AGE)


def record_decline(db, gig_id: int, artist_id: int, user_id=None,
                   source: str = "email") -> bool:
    """Mark this artist as unavailable for this gig. Idempotent."""
    db.execute(text("""
        INSERT INTO gig_artist_declines (gig_id, artist_id, user_id, source)
        VALUES (:g, :a, :u, :s)
        ON CONFLICT(gig_id, artist_id) DO NOTHING
    """), {"g": int(gig_id), "a": int(artist_id),
           "u": int(user_id) if user_id else None, "s": source})
    db.commit()
    logger.info(f"[REMIND] decline gig={gig_id} artist={artist_id} via {source}")
    return True


def clear_decline(db, gig_id: int, artist_id: int) -> None:
    """Undo one, for the "changed my mind" link on the confirmation page."""
    db.execute(text("DELETE FROM gig_artist_declines "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": int(gig_id), "a": int(artist_id)})
    db.commit()


def has_declined(db, gig_id: int, artist_id: int) -> bool:
    return bool(db.execute(text(
        "SELECT 1 FROM gig_artist_declines WHERE gig_id = :g AND artist_id = :a"
    ), {"g": int(gig_id), "a": int(artist_id)}).fetchone())


def decline_count(db, gig_id: int) -> int:
    """How many artists have said they can't play this one.

    Worth surfacing to the venue: eight declines on a Saturday says the pay
    or the date is wrong far more usefully than another blast would.
    """
    row = db.execute(text("SELECT COUNT(*) FROM gig_artist_declines WHERE gig_id = :g"),
                     {"g": int(gig_id)}).fetchone()
    return int(row[0]) if row else 0


# The SQL fragment every recipient query needs. Mirrors the shape of the
# existing `gig_waitlist ... offer_declined` exclusion so it reads the same.
DECLINE_EXCLUSION_SQL = """
          AND a.id NOT IN (
              SELECT artist_id FROM gig_artist_declines WHERE gig_id = :gid
          )"""


def _parse_ts(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(str(val)[:26], fmt)
        except ValueError:
            continue
    return None


def last_blast_at(db, gig_id: int, source: str = None):
    """When artists were last emailed about this gig, optionally by one
    source. `None` means never."""
    sql = ("SELECT sent_at FROM gig_reminder_log WHERE gig_id = :g"
           + (" AND source = :s" if source else "")
           + " ORDER BY sent_at DESC LIMIT 1")
    params = {"g": int(gig_id)}
    if source:
        params["s"] = source
    row = db.execute(text(sql), params).fetchone()
    return _parse_ts(row[0]) if row else None


def cancellation_blast_allowed(db, gig_id: int) -> bool:
    """Has a cancellation blast for this gig gone out too recently?

    Checks only cancellation rows. A venue's manual nudge must never
    suppress this one: a cancellation blast is *news* — the gig just
    became available — and withholding news because someone sent a
    reminder yesterday is a different and worse failure than sending one
    email too many. The asymmetry is deliberate and runs the other way
    too: `cooldown_state`, which gates the manual nudge, looks at every
    row including these.
    """
    last = last_blast_at(db, gig_id, source="cancellation")
    if last is None:
        return True
    from backend.utils import utcnow_naive
    return utcnow_naive() >= last + timedelta(hours=CANCELLATION_COOLDOWN_HOURS)


def _last_sent(db, gig_id: int, audience: str):
    """(when, source) of the last mail this audience got about this gig."""
    row = db.execute(text("""
        SELECT sent_at, COALESCE(source, 'manual') FROM gig_reminder_log
        WHERE gig_id = :g AND (audience = :a OR audience = 'both')
        ORDER BY sent_at DESC LIMIT 1
    """), {"g": int(gig_id), "a": audience}).fetchone()
    if not row or not row[0]:
        return None, None
    return _parse_ts(row[0]), row[1]


def cooldown_state(db, gig_id: int) -> dict:
    """What each audience is allowed right now, and when it next will be.

    Returned to the UI so the dialog can disable a checkbox and say why,
    rather than letting someone write a note and then refusing to send it.
    """
    from backend.utils import utcnow_naive
    now = utcnow_naive()
    out = {}
    for audience, hours in (("preferred", PREFERRED_COOLDOWN_HOURS),
                            ("radius", RADIUS_COOLDOWN_HOURS)):
        last, source = _last_sent(db, gig_id, audience)
        if last is None:
            out[audience] = {"allowed": True, "last_sent": None,
                             "next_allowed": None, "cooldown_hours": hours,
                             "last_source": None}
            continue
        ready = last + timedelta(hours=hours)
        out[audience] = {
            "allowed": now >= ready,
            "last_sent": last.isoformat(),
            "next_allowed": ready.isoformat(),
            "cooldown_hours": hours,
            # So the UI can say what actually went out. "You already
            # reminded them" is wrong and confusing when what really
            # happened is that an artist cancelled and everyone was told.
            "last_source": source,
        }
    return out


def log_send(db, gig_id: int, venue_id: int, user_id, audience: str,
             recipient_count: int, source: str = "manual") -> None:
    """One row per batch of mail about this gig, whoever sent it.

    Cancellation blasts land here too, so the two systems share one
    frequency budget — otherwise the cap is dodged simply by alternating
    channels, and the artist's inbox cannot tell which subsystem sent
    what.
    """
    db.execute(text("""
        INSERT INTO gig_reminder_log
            (gig_id, venue_id, user_id, audience, source, recipient_count)
        VALUES (:g, :v, :u, :a, :s, :n)
    """), {"g": int(gig_id), "v": int(venue_id),
           "u": int(user_id) if user_id else None,
           "a": audience, "s": source, "n": int(recipient_count)})
    db.commit()


# ── who gets it ────────────────────────────────────────────────────────

def _email_enabled(db, user_id, ntype=NOTIFICATION_TYPE) -> bool:
    """Mirrors EmailService.user_has_email_enabled: a missing row means
    enabled, except for the types in BLAST_OFF_DEFAULTS."""
    from backend.email_service import BLAST_OFF_DEFAULTS
    row = db.execute(text("SELECT enabled FROM email_preferences "
                          "WHERE user_id = :u AND notification_type = :t"),
                     {"u": int(user_id), "t": ntype}).fetchone()
    if row is None:
        return ntype not in BLAST_OFF_DEFAULTS
    return row[0] not in (0, "0", False)


# Every exclusion a reminder shares with the existing blasts, so the
# manual path can never reach someone the automatic one would skip. Named
# binds (`:gid`, `:vid`, `:gdate`) because this is spliced into text()
# queries, not the scheduler's positional ones.
_SHARED_EXCLUSIONS = """
          AND a.deleted_at IS NULL
          AND a.id NOT IN (SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid)
          AND a.id NOT IN (SELECT artist_id FROM gig_artist_declines WHERE gig_id = :gid)
          AND a.id NOT IN (SELECT artist_id FROM gig_cancelled_artists
                            WHERE gig_id = :gid
                              AND COALESCE(cancelled_by, '') != 'venue')
          AND a.id NOT IN (
              SELECT artist_id FROM gig_waitlist
              WHERE gig_id = :gid AND offer_declined = 1
          )
          AND a.id NOT IN (
              SELECT artist_id FROM gig_slots
              WHERE gig_id = :gid AND artist_id IS NOT NULL
                AND status IN ('booked','pending_contract',
                               'awaiting_venue_contract','pending_venue_approval')
          )"""

_ARTIST_COLS = """a.id AS artist_id, a.name, u.email, u.id AS user_id,
                  a.artist_type, a.band_formats, a.styles,
                  COALESCE(a.has_own_equipment, 0) AS has_own_equipment"""


def _open_slots(db, gig_id: int, gig: dict) -> list:
    """Open slots, falling back to the gig's own fields where a slot
    inherits them — the same inherit rule the booking page uses."""
    rows = db.execute(text("""
        SELECT slot_number, artist_type, band_formats, styles,
               COALESCE(requires_equipment, 0) AS requires_equipment
        FROM gig_slots WHERE gig_id = :g AND status = 'open'
        ORDER BY slot_number
    """), {"g": int(gig_id)}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["artist_type"] = d.get("artist_type") or gig.get("artist_type")
        d["band_formats"] = d.get("band_formats") or gig.get("band_formats")
        d["styles"] = d.get("styles") or gig.get("styles")
        out.append(d)
    if not out and gig.get("artist_type"):
        out.append({"slot_number": 1, "artist_type": gig.get("artist_type"),
                    "band_formats": gig.get("band_formats"),
                    "styles": gig.get("styles"), "requires_equipment": 0})
    return out


def _eligible(db, artist: dict, slots: list, gig: dict) -> bool:
    """Can this artist actually take one of the open slots, and is anyone
    in the band free that night?

    Reuses `gig_hold._artist_matches_slot` rather than restating the rule:
    type, lineup, style and the equipment gate all live there, and a second
    copy would drift from the booking page the first time one changed.
    """
    from backend.services.gig_hold import _artist_matches_slot
    if slots and not any(_artist_matches_slot(artist, s) for s in slots):
        return False
    try:
        from backend.services.member_availability import everyone_off
        if gig.get("date") and everyone_off(db, int(artist["artist_id"]), gig["date"]):
            return False
    except Exception:
        pass
    return True


# The lead-time windows a venue configures in Notification Settings, in
# the order the blast code considers them: tightest first, so the first
# one that still covers the gig is the one that owns it.
_WINDOW_KEYS = ("open_gig_36h", "open_gig_1w", "open_gig_2w", "open_gig_4w")
_WINDOW_LABEL = {"open_gig_36h": "36-hour", "open_gig_1w": "1-week",
                 "open_gig_2w": "2-week", "open_gig_4w": "4-week"}


def days_until(db, gig: dict):
    """Days from the venue's today to the gig. None if unknowable."""
    from datetime import date as _date, datetime as _dt
    if not gig.get("date"):
        return None
    try:
        d = _dt.strptime(str(gig["date"])[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    try:
        import pytz
        from backend.utils import get_venue_timezone_str
        today = _dt.now(pytz.timezone(
            get_venue_timezone_str(db, int(gig["venue_id"])))).date()
    except Exception:
        today = _date.today()
    return (d - today).days


def owning_window(db, gig: dict):
    """Which of the venue's notice windows covers this gig, and what it says.

    A manual reminder should behave like the automatic blast that would
    fire for this lead time, rather than inventing its own policy. The
    venue has already decided, per window, whether a notice at that range
    waives their frequency limit — typically yes close to the date (fill
    the night) and no further out (don't let one act take every week).
    Reading that here means the popup can explain what is about to happen
    in the venue's own terms instead of announcing a rule nobody set.

    Returns None when nothing covers it — no enabled window reaches this
    far out, so there is no configured intent to borrow.
    """
    du = days_until(db, gig)
    if du is None or du < 0:
        return None
    rows = db.execute(text("""
        SELECT notification_key, time_value, time_unit,
               COALESCE(waive_frequency, 1) AS waives,
               COALESCE(blast_all_enabled, 0) AS blast_all,
               COALESCE(blast_all_radius, 20) AS radius
        FROM venue_email_notifications
        WHERE venue_id = :vid AND enabled = 1
          AND notification_key IN ('open_gig_36h','open_gig_1w',
                                   'open_gig_2w','open_gig_4w')
    """), {"vid": int(gig["venue_id"])}).mappings().all()
    by_key = {r["notification_key"]: r for r in rows}

    def _span_days(r):
        tv = float(r["time_value"] or 1)
        tu = (r["time_unit"] or "weeks").lower()
        return tv / 24 if tu == "hours" else (tv if tu == "days" else tv * 7)

    for key in _WINDOW_KEYS:
        r = by_key.get(key)
        if not r:
            continue
        if du <= _span_days(r):
            return {"key": key, "label": _WINDOW_LABEL.get(key, key),
                    "waives": bool(r["waives"]), "blast_all": bool(r["blast_all"]),
                    "radius": int(r["radius"]), "days_until": du}
    return None


def frequency_waived(db, gig: dict, explicit: bool = False) -> bool:
    """Is this venue's frequency limit in force for this gig right now?

    Three ways it is not:
      * the gig is `frequency_exempt`, or carries a `radius_blast_token`
        — booking treats those as the same thing (gigs.py:2757), so a gig
        that has ever been blasted has no limit left to apply;
      * the caller is about to stamp a token (`explicit`);
      * the venue's own notice window for this lead time waives it.

    The last is the interesting one: rather than inventing a policy for
    manual reminders, this follows whatever the venue already decided an
    automatic notice at this range should do.
    """
    if explicit or gig.get("frequency_exempt") or gig.get("radius_blast_token"):
        return True
    win = owning_window(db, gig)
    return bool(win and win["waives"])


def frequency_days(db, gig: dict, artist_id: int) -> int:
    """This venue's minimum gap between bookings for this artist, in days.
    A per-artist override on `preferred_artists` beats the venue default;
    0 means no limit."""
    row = db.execute(text("""
        SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) AS fd
        FROM venues v
        LEFT JOIN preferred_artists pa
               ON pa.venue_id = v.id AND pa.artist_id = :aid
        WHERE v.id = :vid
    """), {"vid": int(gig["venue_id"]), "aid": int(artist_id)}).mappings().first()
    try:
        return int((row or {}).get("fd") or 0)
    except (TypeError, ValueError):
        return 0


def over_frequency_limit(db, gig: dict, artist_id: int) -> bool:
    """Has this artist played here too recently to take this gig?

    Mirrors `_artist_under_freq_limit` in routes/gigs.py — the same rule
    the cancellation blast uses to decide who to leave out.
    """
    fd = frequency_days(db, gig, artist_id)
    if fd <= 0:
        return False
    row = db.execute(text("""
        SELECT g2.date FROM gigs g2
        JOIN gig_slots gs2 ON gs2.gig_id = g2.id AND gs2.artist_id = :aid
        WHERE g2.venue_id = :vid AND g2.id != :gid
          AND gs2.status IN ('booked','pending_contract',
                             'awaiting_venue_contract','pending_venue_approval')
        ORDER BY ABS(JULIANDAY(g2.date) - JULIANDAY(:d)) LIMIT 1
    """), {"vid": int(gig["venue_id"]), "aid": int(artist_id),
           "gid": int(gig["id"]), "d": str(gig.get("date"))[:10]}).mappings().first()
    if not row:
        return False
    try:
        from datetime import datetime as _dt
        a = _dt.strptime(str(gig["date"])[:10], "%Y-%m-%d")
        b = _dt.strptime(str(row["date"])[:10], "%Y-%m-%d")
        return abs((a - b).days) <= fd
    except Exception:
        return False


def build_recipients(db, gig: dict, want_preferred: bool, want_radius: bool,
                     waive_frequency: bool = False, exclude_artist_ids=None) -> dict:
    """Who should hear about this gig, split by audience.

    Preferred and radius are kept separate all the way through because the
    cooldowns differ and because an artist must never appear in both — a
    venue's preferred artist being counted again as "someone nearby" would
    double their mail and double the complaint risk.
    """
    gid, vid = int(gig["id"]), int(gig["venue_id"])
    slots = _open_slots(db, gid, gig)
    params = {"gid": gid, "vid": vid, "gdate": gig.get("date")}
    # Names, not just counts. "1 artist" is ambiguous the moment a venue
    # has two preferred acts — on one date it means the band inside the
    # frequency limit got waived in, on another it means the *other* band.
    # Saying who removes the whole question.
    out = {"preferred": [], "radius": [], "frequency_blocked": 0,
           "excluded": {"frequency": [], "unavailable": []}}
    seen_users = set()

    waive = frequency_waived(db, gig, explicit=waive_frequency)

    # Artists the venue unticked in the recipient list. Applied here rather
    # than at the send, so the counts the dialog shows and the people who
    # actually get mail are the same set -- a preview that disagrees with
    # the send is worse than no preview (2026-11-12).
    # Tolerant of what a JSON body actually arrives as: ints, numeric
    # strings, and the odd null. `if str(x).strip()` was not enough --
    # str(None) is "None", which is truthy, so a null in the list reached
    # int() and took the whole send down with a TypeError.
    dropped = set()
    for x in (exclude_artist_ids or []):
        try:
            dropped.add(int(str(x).strip()))
        except (TypeError, ValueError):
            continue

    def _collect(rows, bucket):
        for r in rows:
            a = dict(r)
            if dropped and int(a["artist_id"]) in dropped:
                continue
            if not _eligible(db, a, slots, gig):
                # Worth naming separately: an act with nobody free that
                # night is a different fact from one inside the frequency
                # limit, and a venue reading "0 artists" deserves to know
                # which. Only for the venue's own preferred list — the
                # radius list is strangers and naming them is noise.
                if bucket == "preferred" and gig.get("date"):
                    try:
                        from backend.services.member_availability import everyone_off
                        if everyone_off(db, int(a["artist_id"]), gig["date"]):
                            out["excluded"]["unavailable"].append(a.get("name"))
                    except Exception:
                        pass
                continue
            # Don't email someone the booking page will then refuse.
            # Booking skips the frequency check when the gig is
            # `frequency_exempt` or carries a blast token (gigs.py:2757);
            # until then the limit is real and an artist inside it cannot
            # take the gig however nicely they are asked.
            if not waive and over_frequency_limit(db, gig, int(a["artist_id"])):
                out["frequency_blocked"] += 1
                if a.get("name") not in out["excluded"]["frequency"]:
                    out["excluded"]["frequency"].append(a.get("name"))
                continue
            # Every user on the artist, not just whoever owns the account.
            # A band's bookings are often handled by someone other than the
            # owner, each has their own email_preferences row, and the
            # scheduler's open-gig blast has fanned out this way since
            # 2026-10-09 (scheduler.py). Emailing only the owner here would
            # have made the manual reminder quietly reach fewer people than
            # the automatic one it sits beside.
            try:
                from backend.utils import get_all_entity_users
                members = get_all_entity_users(db, "artist", int(a["artist_id"]))
            except Exception:
                members = []
            if not members:
                members = [{"user_id": a.get("user_id"), "email": a.get("email")}]
            for m in members:
                uid, email = m.get("user_id"), m.get("email")
                if not uid or not email or uid in seen_users:
                    continue
                if not _email_enabled(db, uid):
                    continue
                seen_users.add(uid)
                out[bucket].append(dict(a, user_id=uid, email=email))

    if want_preferred:
        _collect(db.execute(text(f"""
            SELECT {_ARTIST_COLS}
            FROM preferred_artists pa
            JOIN artists a ON a.id = pa.artist_id
            JOIN users u ON u.id = a.user_id
            WHERE pa.venue_id = :vid AND pa.status = 'approved'
            {_SHARED_EXCLUSIONS}
        """), params).mappings().all(), "preferred")

    if want_radius and gig.get("v_lat") is not None and gig.get("v_lon") is not None:
        import math
        radius = float(gig.get("blast_radius") or 20)
        lat, lon = float(gig["v_lat"]), float(gig["v_lon"])
        dlat = radius / 69.0
        dlon = radius / (69.0 * max(0.01, math.cos(math.radians(lat))))
        box = dict(params, lat_min=lat - dlat, lat_max=lat + dlat,
                   lon_min=lon - dlon, lon_max=lon + dlon)
        rows = db.execute(text(f"""
            SELECT {_ARTIST_COLS}, a.latitude, a.longitude
            FROM artists a
            JOIN users u ON u.id = a.user_id
            WHERE a.latitude BETWEEN :lat_min AND :lat_max
              AND a.longitude BETWEEN :lon_min AND :lon_max
              AND a.latitude IS NOT NULL AND a.longitude IS NOT NULL
              AND a.id NOT IN (
                  SELECT artist_id FROM preferred_artists
                  WHERE venue_id = :vid AND status = 'approved'
              )
            {_SHARED_EXCLUSIONS}
        """), box).mappings().all()
        # The box is a square; the radius is a circle. Trim the corners.
        near = []
        for r in rows:
            d = _miles(lat, lon, float(r["latitude"]), float(r["longitude"]))
            if d <= radius:
                near.append(r)
        _collect(near, "radius")

    return out


def _miles(lat1, lon1, lat2, lon2) -> float:
    import math
    R = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(min(1.0, math.sqrt(h)))


# ── sending ────────────────────────────────────────────────────────────

def _render(s: str, vars_: dict) -> str:
    """Same mini-template the blasts use: {{var}} plus {{#var}}…{{/var}}
    conditional blocks."""
    import re
    s = re.sub(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}",
               lambda m: m.group(2) if vars_.get(m.group(1)) else "",
               s, flags=re.DOTALL)
    for k, v in vars_.items():
        s = s.replace("{{%s}}" % k, str(v if v is not None else ""))
    return s


def _smtp(db) -> dict:
    rows = db.execute(text("""
        SELECT setting_key, setting_value FROM platform_settings
        WHERE setting_key LIKE '%smtp%' OR setting_key LIKE '%email%'
    """)).mappings().all()
    s = {r["setting_key"]: r["setting_value"] for r in rows}
    user = s.get("platform_email") or s.get("smtp_email") or ""
    pwd = s.get("platform_email_password") or s.get("smtp_password") or ""
    if not user:
        return {}
    # A PASSWORD IS NOT REQUIRED, and demanding one here is why "Remind
    # Artists Now" reported success and sent nothing (owner, 2026-11-12:
    # gig 629, 6 recipients resolved, 0 delivered).
    #
    # Production does not send over SMTP at all: DigitalOcean blocks
    # outbound 25/465/587 from this droplet, so `email_service._smtp_send`
    # goes out through the Zoho Mail HTTPS API and ignores these
    # credentials entirely. `platform_email_password` is therefore
    # legitimately EMPTY -- and a guard that rejects an empty one took all
    # platform mail down for forty hours on 2026-10-14. This module kept
    # its own copy of the check and reintroduced the same fault in one
    # feature.
    #
    # So the password only matters when there is no Zoho transport to use,
    # which is local dev against a real SMTP server.
    try:
        from backend.services import zoho_mail
        have_transport = zoho_mail.is_configured()
    except Exception:
        have_transport = False
    if not have_transport and not pwd:
        return {}
    from email.utils import formataddr
    name = s.get("platform_email_from_name") or ""
    return {
        "server": s.get("platform_smtp_server") or s.get("smtp_server") or "smtp.gmail.com",
        "port": int(s.get("platform_smtp_port") or s.get("smtp_port") or 587),
        "user": user, "password": pwd,
        "from": formataddr((name, user)) if name else user,
        "from_email": user,
    }


def _slots_html(db, gig: dict) -> str:
    """The open slots as a small table. Only open ones: a reminder listing
    a slot that is already booked invites an artist to click through to
    something they cannot take."""
    from backend.services.email_dispatch import format_email_date
    rows = db.execute(text("""
        SELECT slot_number, start_time, end_time, pay, artist_type
        FROM gig_slots WHERE gig_id = :g AND status = 'open'
        ORDER BY slot_number
    """), {"g": int(gig["id"])}).mappings().all()

    def _fmt(t):
        if not t:
            return ""
        try:
            h, m = str(t).split(":")[:2]
            h = int(h)
            return f"{h - 12 if h > 12 else (h or 12)}:{m} {'PM' if h >= 12 else 'AM'}"
        except Exception:
            return str(t)

    def _row(label, value):
        return (f'<tr><td style="padding:6px 12px 6px 0;font-size:13px;color:#9ca3af;'
                f'white-space:nowrap;">{label}</td>'
                f'<td style="padding:6px 0;font-size:14px;color:#374151;">{value}</td></tr>')

    parts = [_row("Date", format_email_date(gig.get("date")) or gig.get("date") or "")]
    if rows:
        for r in rows:
            when = f'{_fmt(r["start_time"])} – {_fmt(r["end_time"])}'
            pay = f' · ${int(float(r["pay"]))}' if r["pay"] else ""
            kind = f' · {r["artist_type"]}' if r["artist_type"] else ""
            parts.append(_row(f'Slot {r["slot_number"]}', when + pay + kind))
    else:
        parts.append(_row("Time", f'{_fmt(gig.get("start_time"))} – {_fmt(gig.get("end_time"))}'))
        if gig.get("pay"):
            try:
                parts.append(_row("Pay", f'${int(float(gig["pay"]))}'))
            except (TypeError, ValueError):
                pass
    return ('<table role="presentation" cellspacing="0" cellpadding="0" border="0" '
            'style="margin:4px 0 0 0;border-top:1px solid #eee;border-bottom:1px solid #eee;">'
            f'<tbody>{"".join(parts)}</tbody></table>')


def send_reminder_emails(db, gig: dict, recipients: dict, note: str) -> int:
    """Send to everyone in `recipients`. Returns how many went out.

    Best-effort per artist: one bad address must not stop the rest, which
    is how every other blast here behaves.
    """
    import html as _html
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    smtp = _smtp(db)
    if not smtp:
        logger.warning("[REMIND] SMTP not configured — nothing sent")
        return 0

    tpl = db.execute(text("SELECT subject, body FROM email_templates "
                          "WHERE template_key = 'venue_gig_reminder' LIMIT 1")).mappings().first()
    if not tpl:
        from backend.email_templates import TEMPLATES
        tpl = TEMPLATES.get("venue_gig_reminder")
    if not tpl:
        logger.error("[REMIND] template venue_gig_reminder missing")
        return 0

    from backend.email_service import _smtp_send, decorate_unsubscribe, site_base_url
    from backend.services.email_dispatch import format_email_date
    base = site_base_url(db)
    slots_html = _slots_html(db, gig)
    address = ", ".join(x for x in (gig.get("address_line_1"), gig.get("city"),
                                    gig.get("state")) if x)
    # The venue's own words, escaped. It is pasted into an HTML email and
    # goes to many people, so it is text, never markup.
    note_html = _html.escape(note or "")

    # Where this actually gets delivered. A demo venue's outreach goes to
    # the platform admin instead of to the artists it names -- every venue
    # on the platform is currently a demo and most artists are real people,
    # so an un-redirected send is a blast to real musicians about a gig
    # that does not exist. See services/demo_mail.py.
    #
    # `False` means "demo venue, and no admin address to send to": fail
    # closed rather than fall through to the real list.
    from backend.services import demo_mail
    redirect = demo_mail.redirect_for_venue(db, gig.get("venue_id"))
    if redirect is False:
        logger.error("[REMIND] demo venue %s has no admin address — nothing sent",
                     gig.get("venue_id"))
        return 0
    if redirect:
        logger.info("[REMIND] demo venue %s — delivering to %s instead of the "
                    "artists named", gig.get("venue_id"), redirect)

    sent = 0
    for bucket in ("preferred", "radius"):
        for a in recipients.get(bucket, []):
            token = sign_response_token(gig["id"], a["artist_id"], a["user_id"])
            variables = {
                "artist_name": a.get("name") or "there",
                "artist_id": str(a["artist_id"]),
                "venue_name": gig.get("venue_name") or "",
                "venue_address": address,
                "date": format_email_date(gig.get("date")) or gig.get("date") or "",
                "venue_note": note_html,
                "slots_html": slots_html,
                # `blast_token` is what lets a non-preferred artist book a
                # gig they were emailed about — see the note in
                # routes/gig_reminders.py. Appended only when the gig
                # carries one; a preferred-only reminder does not need it
                # and should not imply the gig is open to all.
                "booking_url": (f'{base}/app/artist-book-gigs.html'
                                f'?artist_id={a["artist_id"]}&open_gig={gig["id"]}'
                                + (f'&blast_token={gig["radius_blast_token"]}'
                                   if gig.get("radius_blast_token") else '')),
                "not_available_url": f"{base}/api/gig-response/{token}",
            }
            try:
                msg = MIMEMultipart("alternative")
                msg["From"] = smtp["from"]
                msg["To"] = redirect or a["email"]
                _subject = _render(tpl["subject"], variables)
                if redirect:
                    # Name who it was really for, in the subject, so a
                    # redirected inbox is readable rather than a pile of
                    # identical messages.
                    _subject = demo_mail.label(a.get("name"), a.get("email")) + _subject
                msg["Subject"] = _subject
                body = _render(tpl["body"], variables)
                body = decorate_unsubscribe(msg, body, a["user_id"],
                                            NOTIFICATION_TYPE, smtp["from_email"], base)
                msg.attach(MIMEText(body, "html"))
                _smtp_send(smtp["server"], smtp["port"], smtp["user"],
                           smtp["password"], msg,
                           template_key=NOTIFICATION_TYPE,
                           user_id=a["user_id"])
                sent += 1
            except Exception as e:
                logger.error(f"[REMIND] send failed to {a.get('email')}: {e}")
    return sent


def undo_last_send(db, gig_id: int) -> None:
    """Remove the most recent manual send row for this gig.

    The row is written before dispatch so the cooldown closes immediately
    and a double click cannot get through. If the send then reaches
    nobody — SMTP unreachable, or the recipient list emptied between the
    preview and the click — holding the venue off for two days would be
    punishing them for our outage.
    """
    db.execute(text("""
        DELETE FROM gig_reminder_log WHERE id = (
            SELECT id FROM gig_reminder_log
            WHERE gig_id = :g AND COALESCE(source, 'manual') = 'manual'
            ORDER BY sent_at DESC, id DESC LIMIT 1
        )
    """), {"g": int(gig_id)})
    db.commit()
