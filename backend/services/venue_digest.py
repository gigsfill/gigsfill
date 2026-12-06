"""The venue's Monday-morning update: what's booked, and what still isn't.

2026-12-01, the owner, after asking whether the venue was being mailed every
night: *"ONce a week, update on things, like the artist gets, gigs coming up
over the next month, and, a list of gigs that are unpublished or unbooked
depending on the venue user setting would be good to add."*

Two sections, and the second one is the point.

**What's coming up** is the next 30 days of booked nights — date, time, who is
playing, what they're being paid. The artist digest's mirror image, and the
reason the email gets opened at all.

**What still needs them** is the gap list, and *which* gap it is depends on the
venue's booking mode, because the two modes fail in completely different ways:

  * **Drafts** are listed either way: a night saved and never published is
    invisible to every artist, whichever mode the venue is on.
  * at an **`artist_books`** venue an open night reads *"nobody has booked
    it"* — it is out there and visible, waiting on an artist;
  * at a **`venue_books`** venue the same row reads *"nobody picked yet"*,
    because nothing comes to that night on its own:
    `booking_mode.block_direct_booking` 409s every artist on all three
    booking doors, the blasts and the 6am artist digest are gated off, and
    `venue_lineup.finalize` only iterates nights that HAVE a pick. A
    picked-but-unsent night gets its own row, because it is the one that
    looks handled while being just as shut.

Which is why this is one email per venue rather than two: the venue does not
have to know which kind of gap its mode produces, and a venue that switches
mode gets the right list the following Monday without anybody changing a
setting.

**Why weekly and not daily.** The owner, in the same breath: *"verify that we
are not spamming the venue user every night with an update email, that's too
much."* The claim is an atomic `INSERT OR IGNORE` on `venue_digest_log`'s
`UNIQUE(venue_id, week)`, taken BEFORE anything is mailed, so the hourly tick
cannot produce a second one and neither can two scheduler processes. The week
is the VENUE's ISO week, in the venue's own zone.

**A quiet week is silent.** Nothing booked and nothing outstanding sends
nothing, the same rule `services/daily_digest.py` states for the admin
morning mail: an email that says "0 and 0" teaches you to stop opening it,
and then the one that matters goes unread with the rest.
"""

import html as _html
import logging
from datetime import datetime, timedelta

logger = logging.getLogger("gigsfill.venue_digest")

# How far ahead the "coming up" list looks. The owner's "over the next month".
WINDOW_DAYS = 30

# How long the rendered body is kept in `venue_digest_log`. The claim row is
# kept for ever (it is three integers and a week string); the HTML is not.
BODY_RETENTION_DAYS = 120

TEMPLATE_KEY = "venue_weekly_update"
EMPTY_TEMPLATE_KEY = "venue_weekly_nothing_new"
NOTIFICATION_TYPE = "venue_weekly_digest"

# `gig_slots.status` values that mean somebody has the slot. Imported rather
# than retyped: `gig_artists` owns this definition and `_booked_at` in
# billing_mode, the blasts and the payout gate all read it from there.
from backend.services.gig_artists import TAKEN_STATUSES  # noqa: E402


def _esc(v):
    return _html.escape(str(v if v is not None else ""), quote=True)


def _fmt_date(d):
    try:
        y, m, dd = [int(x) for x in str(d)[:10].split("-")]
        return datetime(y, m, dd).strftime("%a %b %d")
    except Exception:
        return str(d or "")


def _fmt_time(t):
    try:
        parts = str(t).strip().split(":")
        h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
        ampm = "AM" if h < 12 else "PM"
        h12 = h % 12 or 12
        return f"{h12}:{m:02d} {ampm}"
    except Exception:
        return str(t or "")


def _fmt_pay(v):
    """NULL is TBD, 0 is a charity night, a figure is a figure.

    `float(x or 0)` collapses the first two into "$0.00", which is the one
    answer that is wrong for both (CLAUDE.md, pay has three states).
    """
    if v is None or str(v).strip() == "":
        return "TBD"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "TBD"
    return "Free" if f == 0 else f"${f:,.2f}"


# ── who is due ────────────────────────────────────────────────────────────

def _settings(conn):
    """(enabled, hour, weekday) for the venue digest."""
    def _get(key, default):
        try:
            row = conn.execute(
                "SELECT setting_value FROM platform_settings "
                "WHERE setting_key = ?", (key,)).fetchone()
            if row and row[0] is not None and str(row[0]).strip() != "":
                return str(row[0]).strip()
        except Exception as e:
            logger.warning("[VENUE_DIGEST] setting %s unreadable: %s", key, e)
        return default

    enabled = _get("venue_weekly_digest_enabled", "true").lower() in ("true", "1")
    try:
        hour = int(_get("venue_weekly_digest_hour", "6"))
    except ValueError:
        hour = 6
    try:
        weekday = int(_get("weekly_digest_weekday", "0"))
    except ValueError:
        weekday = 0
    return enabled, max(0, min(23, hour)), max(0, min(6, weekday))


def due_venues(conn, hour, weekday, clock=None):
    """Venues whose own clock says it is the digest day, at or past the hour.

    **Why "at or past" and not "== hour".** `send_availability_reminders`
    learned this the hard way (2026-10-05): an hour-equality gate gives one
    qualifying tick per week, so a restart or an exception in an earlier job
    in the same run skipped the whole week with nothing logged. Repeats are
    impossible anyway -- the week is claimed -- so the first tick that gets
    through sends and every later one finds the claim taken.

    The catch-up tail runs the day after as well, and stops there: a weekly
    update arriving on Thursday is not the weekly update.

    The clock is the VENUE's, resolved through `VenueClock`, because "Monday
    at 6am" is a statement about the room and this droplet runs UTC -- which
    is already Monday for eight hours of every US Sunday evening.

    **A venue with no readable zone falls back to the PLATFORM clock, not to
    `VenueClock`'s own fallbacks.** Those are built for "has this night
    happened" and both answer in the safe direction for that question --
    `_date_in` goes back a day and `wall_time` returns `"00:00"`, a time no
    set has reached. Here `"00:00"` is never `>= 6`, so such a venue would
    be skipped on the digest day, skipped on the catch-up day, and skipped
    every week after, for ever, with nothing in the log saying so. That is
    the under-inclusive failure CLAUDE.md warns runs in the dangerous
    direction: it silently sends nobody anything. Arriving on the platform's
    Monday instead is the over-inclusive answer, and over-inclusive here
    costs one email on possibly the wrong morning.
    """
    from backend.services.venue_clock import VenueClock
    from backend.utils import venue_zone_name
    clock = clock or VenueClock(conn=conn)
    try:
        rows = conn.execute(
            "SELECT id, timezone, state FROM venues WHERE deleted_at IS NULL "
            "ORDER BY id ASC").fetchall()
    except Exception as e:
        logger.warning("[VENUE_DIGEST] could not list venues: %s", e)
        return []
    out = []
    for r in rows:
        vid = r[0]
        try:
            today, wall = venue_now(conn, vid, clock=clock,
                                    zone=venue_zone_name(r[1], r[2]))
        except Exception as e:
            logger.warning("[VENUE_DIGEST] clock for venue %s: %s", vid, e)
            continue
        days_past = (today.weekday() - weekday) % 7
        if days_past > 1:
            continue
        # The hour applies to the catch-up day too, so a late send never
        # lands at 1am.
        try:
            if int(str(wall).split(":")[0]) < hour:
                continue
        except (ValueError, IndexError):
            continue
        out.append(vid)
    return out


def _platform_now(conn):
    """(date, 'HH:MM') in the platform's own zone."""
    from backend.payout_scheduler import get_platform_timezone
    try:
        now = datetime.now(get_platform_timezone())
    except Exception:
        now = datetime.utcnow()
    return now.date(), now.strftime("%H:%M")


def venue_now(conn, venue_id, clock=None, zone=None):
    """(today, 'HH:MM') for one venue, with the platform-clock fallback.

    The ONE resolver, so the day the digest fires, the week it is claimed on
    and the date its window is measured from cannot disagree. A zoneless
    venue resolved three different ways would claim one week and report
    another's gigs.
    """
    from backend.services.venue_clock import VenueClock
    clock = clock or VenueClock(conn=conn)
    if zone is None:
        from backend.utils import venue_zone_name
        try:
            row = conn.execute(
                "SELECT timezone, state FROM venues WHERE id = ?",
                (int(venue_id),)).fetchone()
            zone = venue_zone_name(row[0], row[1]) if row else None
        except Exception:
            zone = None
    if not zone:
        logger.info("[VENUE_DIGEST] venue %s has no readable zone; using the "
                    "platform clock", venue_id)
        return _platform_now(conn)
    return clock.today(venue_id), clock.wall_time(venue_id)


def iso_week(conn, venue_id, clock=None, today=None):
    """The venue's own ISO week, which is what the send is claimed on."""
    if today is None:
        today = venue_now(conn, venue_id, clock=clock)[0]
    if isinstance(today, str):
        today = datetime.strptime(today[:10], "%Y-%m-%d").date()
    return today.strftime("%G-W%V")


# ── what it says ──────────────────────────────────────────────────────────

def _acts_on(conn, gig):
    """Who is playing this night, one row per act, with that act's pay.

    Both gig shapes. A multi-slot gig carries one artist per `gig_slots`
    row; a single-slot gig carries it on `gigs.artist_id`, and reading only
    one of them is the standard way to miss half the bookings here.

    Its own query rather than `gig_artists.slots_on_raw`, because this needs
    the money columns that helper does not select -- and the status set is
    still imported from there, so "somebody has this slot" keeps one
    definition.
    """
    marks = ",".join("?" for _ in TAKEN_STATUSES)
    try:
        cur = conn.execute(
            f"""SELECT gs.id AS slot_id, gs.slot_number, gs.status,
                       gs.start_time, gs.end_time, gs.artist_id, gs.pay,
                       gs.settled_pay_cents, gs.deal_type, gs.door_pct,
                       gs.guarantee_cents, gs.booked_lineup,
                       a.name AS artist_name
                  FROM gig_slots gs
                  LEFT JOIN artists a ON a.id = gs.artist_id
                 WHERE gs.gig_id = ? AND gs.artist_id IS NOT NULL
                   AND gs.status IN ({marks})
                 ORDER BY gs.slot_number ASC, gs.id ASC""",
            (gig["id"],) + tuple(TAKEN_STATUSES))
        cols = [c[0] for c in cur.description]
        slots = [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.warning("[VENUE_DIGEST] slots for gig %s: %s", gig["id"], e)
        slots = []
    if slots:
        return slots
    if gig.get("artist_id"):
        name = ""
        try:
            row = conn.execute("SELECT name FROM artists WHERE id = ?",
                               (gig["artist_id"],)).fetchone()
            name = (row[0] if row else "") or ""
        except Exception:
            pass
        return [{"artist_name": name, "slot_number": 1,
                 "start_time": gig.get("start_time"),
                 "end_time": gig.get("end_time"), "pay": gig.get("pay"),
                 "artist_id": gig.get("artist_id")}]
    return []


def _act_pay(gig, slot):
    """What this act is being paid on this night, as display text.

    A booked slot's own figure is the settled one, never a base to re-derive
    (CLAUDE.md), and a DOOR slot has no flat figure at all -- quoting one
    there is how "$50 guarantee + 30% of door" got advertised as a flat
    "$120.00", so it says so instead of inventing a number.
    """
    try:
        from backend.services.gig_pay import is_door_slot
        if is_door_slot(slot_row=slot, gig_row=gig):
            return "Door deal"
    except Exception:
        pass
    cents = slot.get("settled_pay_cents")
    if cents is not None and str(cents).strip() != "":
        try:
            return _fmt_pay(float(cents) / 100.0)
        except (TypeError, ValueError):
            pass
    pay = slot.get("pay")
    if pay is None or str(pay).strip() == "":
        pay = gig.get("pay")
    return _fmt_pay(pay)


def _gigs_in_window(conn, venue_id, today, cutoff):
    try:
        cur = conn.execute(
            """SELECT id, date, start_time, end_time, title, pay, status,
                      artist_id, is_draft
                 FROM gigs
                WHERE venue_id = ?
                  AND COALESCE(status, '') != 'cancelled'
                  AND date >= ? AND date <= ?
                ORDER BY date ASC, start_time ASC""",
            (venue_id, today, cutoff))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.warning("[VENUE_DIGEST] gigs for venue %s: %s", venue_id, e)
        return []


def _picked_but_unsent(conn, venue_id, gig_ids):
    """Gig ids with a pick on them that has never been sent.

    The pick lives on the `gig_waitlist` row (`picked_slot_id`), and
    `venue_lineup.finalize` stamps `finalized_at` when the offer goes out --
    so unsent is `picked_slot_id IS NOT NULL AND finalized_at IS NULL`.

    This is the ONLY sender for that fact since 2026-12-06.
    `payout_scheduler.remind_unfinalized_picks` chased the same predicate
    on the hourly beat and was deleted as a duplicate -- the owner, on
    receiving one of its emails: *"I think these should be only sent as
    update emails, like once a week, which I think we currently have"*.
    """
    if not gig_ids:
        return set()
    marks = ",".join("?" for _ in gig_ids)
    try:
        rows = conn.execute(
            f"""SELECT DISTINCT gig_id FROM gig_waitlist
                 WHERE gig_id IN ({marks})
                   AND picked_slot_id IS NOT NULL
                   AND finalized_at IS NULL""",
            tuple(gig_ids)).fetchall()
        return {r[0] for r in rows}
    except Exception as e:
        logger.warning("[VENUE_DIGEST] picks for venue %s: %s", venue_id, e)
        return set()


def _unanswered_showcase_asks(conn, venue_id, today, cutoff):
    """Showcase nights an act has asked this venue about and nobody has
    answered.

    2026-12-01, found on the dive. The weekly update's gap list covered
    drafts, open nights, unpicked nights and unsent picks -- every way a
    night can be waiting on the VENUE except this one. Worse, a venue whose
    only outstanding item was an ask got the empty-calendar email saying
    *"no bookings, no open nights, no drafts"* while an act sat waiting on
    them for a named date: confidently wrong, and about the one thing they
    could have acted on that week.

    `reply IS NULL` is the unanswered state; `showcase_booking`'s
    `pending_for_venue` is the OTHER half (`reply = 'yes'`, still to be put
    on the calendar), and the venue's calendar banner already shows that
    one. Scoped to `claimed_venue_id` like everything else venue-side: a
    pitch is addressed to an email and an email is not an identity.

    A cancelled showcase is not waiting on anybody: the act withdrew it,
    and a weekly email naming it as something to answer would be the same
    confidently-wrong sentence this helper exists to stop.
    """
    try:
        cur = conn.execute(
            """SELECT p.reply_token, s.target_date AS date, s.start_time,
                      s.end_time, a.name AS artist_name
                 FROM showcase_venue_pitches p
                 JOIN artist_showcases s ON s.id = p.showcase_id
                 JOIN artists a ON a.id = p.artist_id
                WHERE p.claimed_venue_id = ?
                  AND p.reply IS NULL
                  AND a.deleted_at IS NULL
                  AND s.gig_id IS NULL
                  AND COALESCE(s.status, '') != 'cancelled'
                  AND s.target_date >= ? AND s.target_date <= ?
                ORDER BY s.target_date ASC, p.id ASC""",
            (int(venue_id), today, cutoff))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        # The table arrives with the schema run; until then a venue simply
        # has no asks, which is its own default.
        logger.warning("[VENUE_DIGEST] showcase asks for venue %s: %s",
                       venue_id, e)
        return []


def gather(conn, venue_id, today, window_days=WINDOW_DAYS):
    """Everything the email reports, as plain data so it can be tested.

    `today` is the VENUE's today, passed in rather than asked of SQL: a gig
    date is venue-local naive text and `date('now')` on this droplet is UTC,
    which for the last hours of every day drops the night dated tonight.
    """
    from backend.services.booking_mode import mode_of, VENUE_BOOKS
    cutoff = (datetime.strptime(today, "%Y-%m-%d")
              + timedelta(days=int(window_days))).strftime("%Y-%m-%d")

    try:
        row = conn.execute(
            "SELECT COALESCE(is_live, 1), COALESCE(payment_status, 'active') "
            "FROM venues WHERE id = ?", (venue_id,)).fetchone()
        hidden = bool(row) and not row[0]
        # 2026-12-01, found on the dive. A suspended venue cannot post a
        # date, publish a draft, blast or start a hold -- `create_gig`,
        # `update_gig`, `new_gig_blast` and `start_hold` are all behind
        # `block_if_suspended` -- so the weekly email's advice *"this is
        # the one thing worth five minutes"* and its Add-dates button were
        # both refused by the server. The gate and the control asking
        # different questions, and the email is the control here.
        suspended = bool(row) and str(row[1] or "") == "suspended"
    except Exception as e:
        logger.warning("[VENUE_DIGEST] venue %s flags: %s", venue_id, e)
        hidden = False
        # Falls to NOT suspended: the note is a correction to otherwise
        # true copy, and telling an active venue its account is suspended
        # is the worse of the two errors.
        suspended = False
    try:
        mode = mode_of(conn, venue_id)
    except Exception as e:
        # Fails to `artist_books`, the default and the mode whose gap list
        # (drafts) is true of both.
        logger.warning("[VENUE_DIGEST] mode for venue %s: %s", venue_id, e)
        mode = "artist_books"
    hand_booked = (mode == VENUE_BOOKS)

    rows = _gigs_in_window(conn, venue_id, today, cutoff)
    unsent = _picked_but_unsent(
        conn, venue_id, [r["id"] for r in rows if not r.get("is_draft")])

    booked, drafts, open_nights, unsent_nights = [], [], [], []
    for g in rows:
        if g.get("is_draft"):
            drafts.append(g)
            continue
        acts = _acts_on(conn, g)
        if acts:
            g = dict(g, acts=acts)
            booked.append(g)
        elif g["id"] in unsent:
            unsent_nights.append(g)
        else:
            open_nights.append(g)

    return {
        "mode": mode,
        "hand_booked": hand_booked,
        "hidden": hidden,
        "suspended": suspended,
        # A night an act has asked about and nobody has answered. Waiting on
        # the venue like everything else in the gap list, and the only one
        # with somebody actively waiting at the other end.
        "showcase_asks": _unanswered_showcase_asks(conn, venue_id, today,
                                                   cutoff),
        "today": today,
        "cutoff": cutoff,
        "window_days": int(window_days),
        "booked": booked,
        "drafts": drafts,
        # At a hand-booking venue an empty night is waiting on the VENUE; at
        # an artist-booking venue it is waiting on an artist, which is not
        # something to nag about.
        "unpicked": open_nights if hand_booked else [],
        "open": [] if hand_booked else open_nights,
        "unsent_picks": unsent_nights,
    }


def _venue_name(conn, venue_id):
    try:
        row = conn.execute("SELECT venue_name FROM venues WHERE id = ?",
                           (venue_id,)).fetchone()
        return (row[0] if row else "") or "your venue"
    except Exception:
        return "your venue"


def _site():
    from backend.email_service import site_base_url
    try:
        return site_base_url()
    except Exception:
        return "https://gigsfill.com"


def _empty_calendar_email(conn, venue_id, data):
    """The venue update for a calendar with nothing on it at all.

    Its own template rather than the main one with both sections collapsed:
    "0 booked, 0 nights open" is a true sentence that tells the reader
    nothing, and the thing worth saying here -- nothing reaches an artist
    until a date is up -- is not a smaller version of the normal email.
    """
    site = _site()
    calendar_url = f"{site}/app/venue-create-gigs.html?venue_id={venue_id}"
    variables = {
        "venue_name": _venue_name(conn, venue_id),
        "window_days": str(data["window_days"]),
        "mode_note": (SUSPENDED_NOTE if data.get("suspended")
                      else HIDDEN_NOTE if data.get("hidden")
                      else EMPTY_NOTE[bool(data["hand_booked"])]),
        "calendar_url": calendar_url,
        # Two POSITIVE flags from one condition: there is no `{{^var}}`
        # inverted pass in any renderer, so an inverted section would mail
        # as literal text.
        "suspended": "1" if data.get("suspended") else "",
        "not_suspended": "" if data.get("suspended") else "1",
        "payments_url": f"{calendar_url}&tab=payments",
        "prefs_url": f"{site}/app/user-profile.html?tab=email",
    }
    return {"ok": True, "reason": "empty calendar", "data": data,
            "variables": variables, "empty": True,
            "counts": {"booked": 0, "attention": 0}}


def _row(cells, muted=False):
    color = "#9ca3af" if muted else "#e5e7eb"
    tds = "".join(
        f'<td style="padding:7px 10px;font-size:13px;color:{color};'
        f'border-bottom:1px solid rgba(255,255,255,0.06);">{c}</td>'
        for c in cells)
    return f"<tr>{tds}</tr>"


def _table(headings, rows):
    if not rows:
        return ""
    head = "".join(
        f'<th style="padding:6px 10px;text-align:left;font-size:11px;'
        f'letter-spacing:0.04em;text-transform:uppercase;color:#9ca3af;'
        f'border-bottom:1px solid rgba(255,255,255,0.12);">{h}</th>'
        for h in headings)
    return ('<table role="presentation" cellpadding="0" cellspacing="0" '
            'style="width:100%;border-collapse:collapse;margin:6px 0 2px 0;">'
            f"<tr>{head}</tr>{''.join(rows)}</table>")


def render_upcoming(data):
    """The booked nights, one row per act, as composed HTML.

    Per act rather than per night, because the pay and the set times are the
    ACT's, and a two-act night with one figure on it is the shape that put a
    headliner's $400 behind an opener's $150 everywhere it was quoted.
    """
    rows = []
    for g in data["booked"]:
        for s in g["acts"]:
            start = s.get("start_time") or g.get("start_time")
            end = s.get("end_time") or g.get("end_time")
            when = _fmt_time(start)
            if end:
                when += f" – {_fmt_time(end)}"
            rows.append(_row([
                _esc(_fmt_date(g["date"])),
                _esc(when),
                _esc(s.get("artist_name") or "—"),
                _esc(_act_pay(g, s)),
            ]))
    return _table(("Date", "Time", "Artist", "Pay"), rows)


# What becomes of a night with nobody on it, which is the whole reason the
# second list is worth sending -- and differs completely by mode. The
# hand-booking sentence is the one the owner asked for in the send paths on
# 2026-11-30 ("do they go live and any artist can book? dont think so"), and
# it is the expensive instinct to correct: a venue that believes an unpicked
# night opens itself up to whoever books first will leave it alone.
# A venue that has switched itself HIDDEN is a third case, and without it the
# `artist_books` sentence below is simply false for them: `is_live = 0` keeps
# the venue out of public search, out of the artist calendar, out of both
# blasts and out of the 6am digest (`gig_visibility.venue_live_only_sql`), so
# "visible to artists in range" describes nothing. An accurate-sounding
# sentence saying the opposite of the truth is the failure this codebase keeps
# finding, so it gets its own answer.
# Precedence over HIDDEN_NOTE, deliberately: a suspended venue told to
# switch itself back on has been given advice that will not work, and the
# suspension is the blocker underneath either way. It names Payments
# rather than a reason string, because `payment_suspension_reason` holds
# operator text ("Payment failed: card_declined") that is not a sentence
# for the venue.
SUSPENDED_NOTE = (
    "Your venue is SUSPENDED over a payment problem, so nothing new can go "
    "up until it is sorted \u2014 posting a date, publishing a draft and "
    "sending a blast are all switched off, and your nights are out of the "
    "artist calendar. Open the Payments tab and fix the card on file; "
    "everything comes straight back, including any charge that was waiting.")

HIDDEN_NOTE = ("Your venue is currently HIDDEN, so none of these nights is "
               "visible to artists \u2014 they are out of public search, out "
               "of the artist calendar, and out of every blast and digest. "
               "Switch your venue back on when you are ready to be found.")

# What happens once a date IS up there, for the venue whose calendar is
# empty. MODE_NOTE below answers a different question -- what becomes of a
# night that exists and has nobody on it -- and reads oddly when there is
# no night at all.
EMPTY_NOTE = {
    # "artists in range" was wrong in this mode and became visibly so on
    # 2026-12-03, when a hand-booking venue's calendar stopped being
    # hidden from acts outside its roster: `block_if_not_roster` refuses
    # availability from anyone the venue has not approved, so the acts
    # that can answer are the venue's own list and not everybody nearby.
    True: ("You pick who plays, so a date goes up and then waits for you: "
           "the artists on your preferred list can mark themselves "
           "available for it, you choose one, and the offer goes out when "
           "you press Finalize. Nothing is published to whoever books "
           "first."),
    False: ("Once a night is up and published, artists in range can see it "
            "and book it themselves \u2014 you only hear from us when "
            "somebody does. A night left as a DRAFT is invisible to them, "
            "so publishing is the step that matters."),
}

MODE_NOTE = {
    True: ("Nothing happens to a night with nobody picked. Artists cannot "
           "book your dates directly, and the automatic blasts and the "
           "morning digest are switched off for your venue \u2014 so an "
           "unpicked night keeps collecting availability and nothing else. "
           "Pick an act on the Line Up tab and press Finalize to send the "
           "offer; a pick on its own tells the act nothing."),
    False: ("An open night is visible to artists in range and they can book "
            "it themselves. A night saved as a DRAFT is not \u2014 nobody "
            "can see it or book it until you publish it."),
}


def render_attention(data):
    """The nights still needing the venue, labelled with WHY.

    The table's heading is **"Still to fill"**, and it was "Still without
    an artist" until 2026-12-01. One of these row kinds is a showcase ask
    -- *"{artist} asked -- waiting on you"* -- so that heading filed an
    artist who was literally waiting under a line saying there was not
    one. "Still to fill" is true of all five kinds and reads correctly
    above an ask: here is a night to fill, and somebody has asked for it.

    One table with a reason column rather than three tables, because the
    venue's question is "what do I have to do this week" and the answer is
    one list in date order.
    """
    rows = []
    labelled = (
        # Added to the same date-ordered list rather than hoisted above it:
        # the venue is scanning "what is coming up that needs me", and one
        # kind of row jumping the date order makes that harder to read. It
        # stands out by its LABEL, which names the act waiting.
        [(g, f"{g.get('artist_name') or 'An act'} asked — waiting on you")
         for g in (data.get("showcase_asks") or [])]
        + [(g, "Not published — no artist can see it") for g in data["drafts"]]
        + [(g, "Picked, offer never sent") for g in data["unsent_picks"]]
        + [(g, "Nobody picked yet") for g in data["unpicked"]]
        + [(g, "Open — nobody has booked it") for g in data["open"]]
    )
    labelled.sort(key=lambda t: (str(t[0]["date"] or ""),
                                 str(t[0].get("start_time") or "")))
    for g, why in labelled:
        when = _fmt_time(g.get("start_time")) if g.get("start_time") else ""
        rows.append(_row([
            _esc(_fmt_date(g["date"])),
            _esc(when),
            _esc(why),
        ], muted=True))
    return _table(("Date", "Time", "Needs"), rows)


def attention_count(data):
    return (len(data["drafts"]) + len(data["unsent_picks"])
            + len(data["unpicked"]) + len(data["open"])
            + len(data.get("showcase_asks") or []))


def build(conn, venue_id, today, window_days=WINDOW_DAYS,
          allow_empty=True):
    """Render one venue's update. `{"ok": False}` when there is nothing to say.

    Returns the same shape as `open_gig_digest.build_digest_for_user` so the
    two digests can be previewed and reasoned about the same way.

    **`allow_empty` defaults True since 2026-12-01.** The owner: *"venue
    user should also get a weekly update email even if nothing
    happening...again, keep gigsfill in front of them"* -- the artist side's
    rule applied here. A venue reaches the empty state only with NOTHING in
    the window: no bookings, no drafts, no open nights, no picks. That is a
    venue nothing can happen for, which is exactly when hearing from us is
    worth something, so the quiet version says so and asks for dates.

    It stays a parameter rather than being dropped, because the preview and
    admin paths want to ask "is there anything to report" without rendering
    an email, and because a future daily mode would need the artist side's
    answer (silence) rather than this one.
    """
    data = gather(conn, venue_id, today, window_days)
    n_booked = sum(len(g["acts"]) for g in data["booked"])
    n_att = attention_count(data)
    if not n_booked and not n_att:
        if not allow_empty:
            return {"ok": False, "reason": "nothing to say", "data": data}
        return _empty_calendar_email(conn, venue_id, data)

    try:
        row = conn.execute(
            "SELECT venue_name FROM venues WHERE id = ?", (venue_id,)
        ).fetchone()
        vname = (row[0] if row else "") or "your venue"
    except Exception:
        vname = "your venue"

    from backend.email_service import site_base_url
    try:
        site = site_base_url()
    except Exception:
        site = "https://gigsfill.com"
    calendar_url = f"{site}/app/venue-create-gigs.html?venue_id={venue_id}"

    variables = {
        "venue_name": vname,
        "booked_count": str(n_booked),
        "attention_count": str(n_att),
        "window_days": str(data["window_days"]),
        "upcoming_html": render_upcoming(data),
        "gaps_html": render_attention(data),
        "mode_note": (SUSPENDED_NOTE if data.get("suspended")
                      else HIDDEN_NOTE if data.get("hidden")
                      else MODE_NOTE[bool(data["hand_booked"])]),
        # Two POSITIVE flags, carrying "1" or "". There is no `{{^var}}`
        # inverted pass in any renderer, and `{{#booked_count}}` would not do
        # it either: the count is a STRING, so "0" is truthy and the empty
        # section would stay open on exactly the week it should close.
        "has_booked": "1" if n_booked else "",
        "has_gaps": "1" if n_att else "",
        "calendar_url": calendar_url,
        # Deep-linked with `?tab=`, the convention on both calendar pages;
        # there is no hash handling anywhere, so `#lineup` is inert.
        "lineup_url": (f"{calendar_url}&tab=lineup" if data["hand_booked"]
                       else calendar_url),
    }
    return {"ok": True, "reason": None, "data": data,
            "variables": variables,
            "counts": {"booked": n_booked, "attention": n_att}}


# ── sending it ────────────────────────────────────────────────────────────

def _claim_week(conn, venue_id, week):
    """True the first time this (venue, week) is claimed, False ever after."""
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO venue_digest_log (venue_id, week, sent_at) "
            "VALUES (?, ?, datetime('now'))", (venue_id, week))
        getattr(conn, "connection", conn).commit()
        return (cur.rowcount or 0) > 0
    except Exception as e:
        logger.warning("[VENUE_DIGEST] claim venue %s week %s failed: %s",
                       venue_id, week, e)
        return False


def _recipients(conn, venue_id):
    """Every address on the venue, each paired with ITS OWN user id.

    The pairing is the point. `user_has_email_enabled(user_id, type)` decides
    whether the mail is sent at all, so a loop that varies the address while
    passing the owner's id answers for people it never asked -- which is how
    an owner who had switched waitlist offers off silenced them for bandmates
    who had not (`waitlist._artist_addresses`, 2026-11-30). The unsubscribe
    header needs the same pairing for the same reason.
    """
    try:
        rows = conn.execute(
            """SELECT u.id, u.email FROM users u
                 JOIN venues v ON v.user_id = u.id
                WHERE v.id = ? AND u.email IS NOT NULL AND u.email != ''
               UNION
               SELECT u.id, u.email FROM users u
                 JOIN entity_users eu ON u.id = eu.user_id
                WHERE eu.entity_type = 'venue' AND eu.entity_id = ?
                  AND u.email IS NOT NULL AND u.email != ''""",
            (venue_id, venue_id)).fetchall()
    except Exception as e:
        logger.warning("[VENUE_DIGEST] recipients for venue %s: %s",
                       venue_id, e)
        return []
    return [(r[0], r[1]) for r in rows]


def _wants_it(conn, user_id):
    try:
        row = conn.execute(
            "SELECT enabled FROM email_preferences "
            "WHERE user_id = ? AND notification_type = ?",
            (user_id, NOTIFICATION_TYPE)).fetchone()
    except Exception:
        return True                      # fail open: no row means yes
    return True if row is None else bool(row[0])


def _render(conn, variables, empty=False):
    """The template row, with the inline body as the fresh-database fallback.

    Every email to a user is a template so the operator can read what is
    going out (the owner's standing rule), and `_render_template`'s fallback
    exists only for a database that has not synced `email_templates.py` yet.
    """
    # NOTE on escaping: `_render_template` renders through
    # `payout_scheduler._render_vars`, the one renderer of the four that does
    # NOT escape -- so `venue_name` is interpolated raw, as it is by every
    # other sender in that module. That is safe here for the reason it is
    # safe there: the recipients are the venue's OWN team, so a venue putting
    # markup in its own name reaches only itself. Everything composed in this
    # module escapes its own values (`_esc`), because those include ARTIST
    # names, which reach a different party.
    from backend.payout_scheduler import _render_template
    if empty:
        # The fallback branches on the suspension for the same reason the
        # template does: it is the degraded path, not a different audience,
        # and "add some dates" is refused by `create_gig` either way. A
        # fallback that tells a suspended venue the wrong thing is the bug
        # surviving in the one place nobody reads.
        _susp = bool(variables.get("suspended"))
        _advice = ("" if _susp else
                   " Nothing reaches an artist until a date is up there.")
        _cta = ((variables.get("payments_url") or "", "Sort out payment")
                if _susp else (variables["calendar_url"],
                               "Add dates to my calendar"))
        return _render_template(
            conn, EMPTY_TEMPLATE_KEY, variables,
            f"Nothing on the calendar at {variables['venue_name']}",
            f"<p>Hi {_esc(variables['venue_name'])} — there is nothing on "
            f"your calendar for the next {_esc(variables['window_days'])} "
            f"days: no bookings, no open nights, no drafts."
            f"{_advice}</p>"
            f"<p>{_esc(variables['mode_note'])}</p>"
            f'<p><a href="{_esc(_cta[0])}">{_cta[1]}</a></p>')
    # "still to fill", NOT "nights open" (2026-12-01). `attention_count`
    # counts every kind of gap, and "open" is a STATE this platform has:
    # it means an artist can book it. Three of the five kinds are not
    # that -- a DRAFT is invisible, and at a `venue_books` venue
    # `block_direct_booking` 409s an artist on all three booking doors, so
    # "open" there is the opposite of true. Nor is it true at a HIDDEN
    # venue, where nothing is visible to anybody and the subject line is
    # what gets read in the inbox before the note in the body corrects it.
    fallback_subject = (f"The next {variables['window_days']} days at "
                        f"{variables['venue_name']}: "
                        f"{variables['booked_count']} booked, "
                        f"{variables['attention_count']} still to fill")
    fallback_body = (
        f"<p>The next {_esc(variables['window_days'])} days at "
        f"{_esc(variables['venue_name'])}: "
        f"{_esc(variables['booked_count'])} booked, "
        f"{_esc(variables['attention_count'])} night(s) with nobody on them "
        f"yet. This lands every Monday morning.</p>"
        f"{variables['upcoming_html']}{variables['gaps_html']}"
        f'<p><a href="{_esc(variables["calendar_url"])}">'
        f"Open my calendar</a></p>")
    return _render_template(conn, TEMPLATE_KEY, variables,
                            fallback_subject, fallback_body)


def prune_bodies(conn, days=BODY_RETENTION_DAYS):
    """Drop the stored HTML off old rows, keeping the claim."""
    try:
        cutoff = (datetime.utcnow() - timedelta(days=int(days))
                  ).strftime("%Y-%m-%d %H:%M:%S")
        # The cutoff is computed in Python and BOUND, so this asks SQL for
        # no clock at all -- and a 120-day retention sweep is a platform
        # measure rather than a venue's night, so there is nothing here for
        # the venue clock to answer.
        cur = conn.execute(
            "UPDATE venue_digest_log SET body_html = NULL "
            "WHERE body_html IS NOT NULL AND sent_at < ?",
            (cutoff,))
        getattr(conn, "connection", conn).commit()
        return cur.rowcount or 0
    except Exception as e:
        logger.warning("[VENUE_DIGEST] body prune failed: %s", e)
        return 0


def send_weekly_venue_digest(conn, smtp_config=None, today=None, clock=None,
                             window_days=WINDOW_DAYS):
    """Send this week's update to every venue whose clock says it is due.

    Returns the number of venues emailed. Per-venue isolation, like
    `process_payouts_now`'s loop: one venue's bad row must not stop every
    venue after it.
    """
    enabled, hour, weekday = _settings(conn)
    if not enabled:
        return 0

    from backend.services.venue_clock import VenueClock
    clock = clock or VenueClock(conn=conn)
    venues = due_venues(conn, hour, weekday, clock=clock)
    if not venues:
        return 0

    from backend.scheduler import send_email
    if smtp_config is None:
        # `scheduler.get_smtp_settings`, NOT `payout_scheduler`'s. The two
        # return different shapes for the same question: this module mails
        # through `scheduler.send_email`, which wants the BUILT config
        # (`username`/`password`/`server`/`port`/`from_email`), while
        # `payout_scheduler._get_smtp_settings` returns the raw
        # `platform_settings` rows its own `_send_html_email` reads. Passing
        # the second to the first is a `KeyError: 'username'` -- which the
        # wired scheduler path never hit, because it always passes a config,
        # so only a caller using this fallback would ever have found it.
        from backend.scheduler import get_smtp_settings
        smtp_config = get_smtp_settings(conn.cursor())

    sent = 0
    for venue_id in venues:
        try:
            v_today = today or venue_now(conn, venue_id,
                                         clock=clock)[0].isoformat()
            built = build(conn, venue_id, v_today, window_days)
            if not built["ok"]:
                continue
            week = iso_week(conn, venue_id, clock=clock, today=v_today)
            # Claimed BEFORE the send, so a crash between here and the SMTP
            # call costs this venue one week rather than risking two emails.
            if not _claim_week(conn, venue_id, week):
                continue

            recipients = [(uid, addr) for uid, addr in _recipients(conn, venue_id)
                          if _wants_it(conn, uid)]
            if not recipients:
                logger.info("[VENUE_DIGEST] venue %s has nobody to mail; "
                            "claim already taken", venue_id)
                continue

            subject, body = _render(conn, built["variables"],
                                    empty=bool(built.get("empty")))
            ok = 0
            for uid, addr in recipients:
                try:
                    if send_email(smtp_config, addr, subject, body,
                                  unsub_user_id=uid,
                                  unsub_type=NOTIFICATION_TYPE,
                                  template_key=(EMPTY_TEMPLATE_KEY
                                                if built.get("empty")
                                                else TEMPLATE_KEY)):
                        ok += 1
                except Exception as e:
                    logger.warning("[VENUE_DIGEST] send to %s failed: %s",
                                   addr, e)
            try:
                conn.execute(
                    "UPDATE venue_digest_log SET subject = ?, body_html = ?, "
                    "booked_count = ?, attention_count = ?, "
                    "recipient_count = ? WHERE venue_id = ? AND week = ?",
                    (subject, body, built["counts"]["booked"],
                     built["counts"]["attention"], ok, venue_id, week))
                getattr(conn, "connection", conn).commit()
            except Exception as e:
                logger.warning("[VENUE_DIGEST] snapshot venue %s: %s",
                               venue_id, e)
            if ok:
                sent += 1
            logger.info("[VENUE_DIGEST] venue %s week %s: %s booked, "
                        "%s needing attention -> %s/%s recipient(s)",
                        venue_id, week, built["counts"]["booked"],
                        built["counts"]["attention"], ok, len(recipients))
        except Exception as e:
            logger.warning("[VENUE_DIGEST] venue %s failed: %s", venue_id, e,
                           exc_info=True)
    prune_bodies(conn)
    return sent
