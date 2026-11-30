"""A pick that was never finalized: who is told, and what survives.

2026-11-30, the owner, about gig 776 on his own calendar: *"if the date
passes without it being finalized, what do we do about the gig? I'm
guessing we just leave it as is and it's not in the past so who cares,
but we still have a record of it"*.

Neither half of that guess was true. Traced through the schedulers, a
`venue_books` night with a pick and no Finalize went like this:

  * at the gig's start/end, both waitlist sweeps deleted the
    `gig_waitlist` row -- and `picked_slot_id` LIVES on that row, so the
    venue's record of who they had chosen went with it;
  * two days later `_prune_expired_unbooked_gigs` matched (status 'open',
    no booked slot, no transactions) and deleted the gig outright
    through `delete_gig_completely`, so there was no record at all;
  * and the act was told nothing at either step, because
    `notify_offers_date_removed` only fires for
    `source='hold' AND offer_sent = 1`.

Two things changed, and this file pins both.

**The pick outlives the gig's start**, while the night went UNFILLED, so
the record and the gig disappear together instead of two days apart. Only
while unfilled: once a slot is booked the waitlist data really is spent,
and keeping it would pile rows onto every past booked gig forever.

**And the venue gets told, once.** There was a nag for a draft you never
published and none for a pick you never sent -- the louder silence of the
two, because an unpublished draft looks unfinished while a night with a
pick on it looks handled. The owner set both windows:

    *"we need to remind the venue user a long time before this. 30 days
    might be a good number. but, if the user is actively building their
    calendar i don't want to bombard them with messages... so 30 days
    seems a decent amount of time that they might have let something slip
    through the cracks."*

So: `PICK_REMINDER_WINDOW_DAYS = 30` is the "long time before", and
`PICK_REMINDER_SETTLE_HOURS = 48` is "don't bombard me". The second is
not theoretical -- when this was written, two of the three unfinalized
picks in the live database had been made in the previous ten minutes,
while the owner was looking at the calendar.
"""
import io
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

import backend.payout_scheduler as ps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: A fixed instant to reason from, so neither window depends on the hour
#: the suite runs. Chicago is UTC-6, so 02:00 UTC is 20:00 the day before
#: -- the disagreement the clock rules are about, kept here on purpose.
NOW = datetime(2026, 6, 15, 2, 0, 0)          # naive UTC, as the DB stores
CHICAGO_TODAY = "2026-06-14"


def _d(days):
    """A date `days` from the venue's today, as 'YYYY-MM-DD'."""
    return (datetime.strptime(CHICAGO_TODAY, "%Y-%m-%d")
            + timedelta(days=days)).strftime("%Y-%m-%d")


def _stamp(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def board(db, monkeypatch):
    """A `venue_books` venue with nights at assorted distances, each with
    a pick nobody sent."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (71, 'V', 'Owner', 'v71@example.test', 'h'),
               (72, 'A', 'Owner', 'a72@example.test', 'h'),
               (73, 'V', 'Manager', 'mgr73@example.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone,
                            booking_mode)
        VALUES (71, 71, 'The Board', 'Shawnee', 'KS', 'America/Chicago',
                'venue_books')"""))
    db.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('venue', 71, 73, 'member')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (71, 72, 'Picked Act', 'Shawnee', 'KS', 'Live Band')"""))
    db.commit()
    return {"venue": 71, "artist": 71}


def _night(db, gig_id, date, picked_hours_ago=72, status="open",
           booked_slot=False, venue_id=71, artist_id=71):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (:g, :v, :d, '19:00', '23:00', 300, :s, 1, 'Live Band')"""),
        {"g": gig_id, "v": venue_id, "d": date, "s": status})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (:sid, :g, 1, '19:00', '23:00', 300, :st, :aid)"""),
        {"sid": gig_id * 10 + 1, "g": gig_id,
         "st": "booked" if booked_slot else "open",
         "aid": artist_id if booked_slot else None})
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, offer_sent,
                                  picked_at, picked_slot_id, finalized_at)
        VALUES (:g, :aid, 'availability', 0, :pa, :sid, NULL)"""),
        {"g": gig_id, "aid": artist_id, "pa": _stamp(picked_hours_ago),
         "sid": gig_id * 10 + 1})
    db.commit()


def _raw(db):
    """The session's DBAPI connection, with `row_factory` set.

    `backend.db.get_db_connection` sets `sqlite3.Row`, and this module's
    helpers index by NAME (`_get_entity_emails` reads `r["email"]`), so a
    harness that hands over a bare connection tests a shape production
    never sees -- it raised `tuple indices must be integers` on the first
    run, which looked like a bug in the sender and was a bug in here.
    """
    # `.connection` is a pool `_ConnectionFairy`, a PROXY -- setting
    # `row_factory` on it assigns an attribute nothing reads. The real
    # sqlite3 connection is `dbapi_connection`.
    fairy = db.connection().connection
    raw = getattr(fairy, "dbapi_connection", fairy)
    raw.row_factory = sqlite3.Row
    return raw


@pytest.fixture
def mail(monkeypatch):
    """Nothing leaves. Returns (to, subject, body) tuples."""
    out = []
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda settings, to, subj, body, **k:
                            out.append((to, subj, body)))
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    return out


def _run(db, **kw):
    return ps.remind_unfinalized_picks(_raw(db), now=NOW,
                                       today=CHICAGO_TODAY, **kw)


# ── the window the owner asked for ───────────────────────────────────────

def test_a_pick_inside_thirty_days_is_reminded_about(db, board, mail):
    _night(db, 7101, _d(20))
    assert _run(db) == 1, "the venue was not reminded"
    assert len(mail) == 2, (
        "one email per venue USER -- the owner and the manager: %r"
        % [m[0] for m in mail])
    to = sorted(m[0] for m in mail)
    assert to == ["mgr73@example.test", "v71@example.test"], to
    assert _d(20) in mail[0][2], mail[0][2]


def test_a_night_further_out_than_thirty_days_is_left_alone(db, board, mail):
    """The owner's whole point: a venue still building its calendar knows
    it has nights to fill, and nagging about them is noise."""
    _night(db, 7102, _d(45))
    assert _run(db) == 0, "a night 45 days out was treated as slipping"
    assert mail == []


def test_the_boundary_day_counts_as_inside(db, board, mail):
    """Thirty days out is the day the reminder is FOR."""
    _night(db, 7103, _d(ps.PICK_REMINDER_WINDOW_DAYS))
    assert _run(db) == 1
    _night(db, 7104, _d(ps.PICK_REMINDER_WINDOW_DAYS + 1))
    # 7103 already claimed; 7104 alone must not earn a second email.
    assert _run(db) == 0


def test_a_past_night_is_not_nagged_about(db, board, mail):
    """Nothing can be done about it, and a reminder that arrives after
    the fact is how a sender gets filtered to a folder nobody opens."""
    _night(db, 7105, _d(-3))
    assert _run(db) == 0
    assert mail == []


# ── "don't bombard me" ───────────────────────────────────────────────────

def test_a_pick_made_minutes_ago_is_not_mentioned(db, board, mail):
    """The guard that stops this reminder from being noise, and the case
    that was live in the database when it was written: two of three
    unfinalized picks had been made in the previous ten minutes, while
    the owner was on the calendar."""
    _night(db, 7106, _d(10), picked_hours_ago=0)
    assert _run(db) == 0, (
        "a pick made moments ago was treated as an oversight")
    assert mail == []


def test_a_pick_just_under_the_settle_window_still_waits(db, board, mail):
    _night(db, 7107, _d(10),
           picked_hours_ago=ps.PICK_REMINDER_SETTLE_HOURS - 1)
    assert _run(db) == 0
    assert mail == []


def test_a_pick_past_the_settle_window_is_mentioned(db, board, mail):
    _night(db, 7108, _d(10),
           picked_hours_ago=ps.PICK_REMINDER_SETTLE_HOURS + 1)
    assert _run(db) == 1


def test_a_pick_with_no_timestamp_is_left_alone(db, board, mail):
    """An unreadable `picked_at` is not evidence that 48 hours passed.
    The guard fails towards silence, which is the recoverable direction:
    the venue can still see the pick on their own board."""
    _night(db, 7109, _d(10))
    db.execute(text("UPDATE gig_waitlist SET picked_at = NULL "
                    "WHERE gig_id = 7109"))
    db.commit()
    assert _run(db) == 0
    assert mail == []


def test_the_same_night_is_never_mentioned_twice(db, board, mail):
    """One email per night for the life of that night. The draft reminder
    repeats weekly; this one deliberately does not, because four emails
    about one night inside the window IS the bombardment."""
    _night(db, 7110, _d(12))
    assert _run(db) == 1
    mail.clear()
    assert _run(db) == 0, "a second reminder went out for the same night"
    assert mail == []


def test_a_week_later_it_still_does_not_mention_it_again(db, board, mail):
    """Once ever, not once a week -- and the two are indistinguishable
    inside a single run, which is why this advances the clock.

    `remind_unpublished_drafts` deliberately repeats weekly: a draft is a
    thing you forgot to finish, and a weekly nudge is proportionate. A
    pick is not. Four emails about one night inside the 30-day window is
    the bombardment the owner asked not to send, so the key carries no
    week -- and a mutation that puts one back passed every other test in
    this file.
    """
    _night(db, 7120, _d(25))
    assert _run(db) == 1
    mail.clear()
    for weeks_on in (1, 2, 3):
        later = (datetime.strptime(CHICAGO_TODAY, "%Y-%m-%d")
                 + timedelta(days=7 * weeks_on)).strftime("%Y-%m-%d")
        assert ps.remind_unfinalized_picks(_raw(db), now=NOW,
                                           today=later) == 0, (
            "a second reminder went out %d week(s) later; the claim key "
            "has a week in it again" % weeks_on)
    assert mail == [], [m[1] for m in mail]


def test_finalizing_the_soonest_night_lets_the_next_one_be_mentioned(db,
                                                                      board,
                                                                      mail):
    """The anchor advances, so a venue with several of these hears about
    each one -- just never twice."""
    _night(db, 7111, _d(5))
    _night(db, 7112, _d(25))
    assert _run(db) == 1
    first = mail[0][2]
    assert _d(5) in first and _d(25) in first, (
        "the email should list every unsent night, not only the anchor")
    mail.clear()
    db.execute(text("UPDATE gig_waitlist SET finalized_at = :n "
                    "WHERE gig_id = 7111"), {"n": _stamp(1)})
    db.commit()
    assert _run(db) == 1, (
        "after the soonest night was sent, the next one earned its own "
        "reminder")
    assert _d(25) in mail[0][2]


# ── who it is, and is not, for ───────────────────────────────────────────

def test_an_artist_books_venue_is_not_reminded(db, board, mail):
    """Finalize is a `venue_books` control. A venue that has switched
    modes cannot press a button it is no longer shown."""
    db.execute(text("UPDATE venues SET booking_mode = 'artist_books' "
                    "WHERE id = 71"))
    db.commit()
    _night(db, 7113, _d(10))
    assert _run(db) == 0
    assert mail == []


def test_a_finalized_pick_is_not_a_pending_one(db, board, mail):
    _night(db, 7114, _d(10))
    db.execute(text("UPDATE gig_waitlist SET finalized_at = :n, "
                    "offer_sent = 1 WHERE gig_id = 7114"), {"n": _stamp(2)})
    db.commit()
    assert _run(db) == 0
    assert mail == []


def test_a_cancelled_night_is_not_nagged_about(db, board, mail):
    _night(db, 7115, _d(10), status="cancelled")
    assert _run(db) == 0


def test_the_email_says_what_happens_if_nothing_is_done(db, board, mail):
    """The reminder exists because the consequence is invisible, so the
    body has to name it: the act has not been told, and the night is not
    opened up to anybody else."""
    _night(db, 7116, _d(10))
    _run(db)
    body = mail[0][2].lower()
    assert "finalize" in body, body[:400]
    assert "not been told" in body or "has not been told" in body, body[:400]


# ── the template, per the owner's standing rule ──────────────────────────

def test_the_reminder_is_a_template_admin_can_see():
    """*"all communications to users should be in email templates so I can
    always see what is going out"*. And the variables the hint advertises
    have to be the ones the body declares, or admin is told to use a
    `{{var}}` that mails as literal text."""
    import re
    src = io.open(os.path.join(ROOT, "backend/email_templates.py"),
                  encoding="utf-8").read()
    assert '"venue_unfinalized_picks"' in src, (
        "the reminder has no template, so it cannot be read or edited in "
        "the admin UI")
    # Sliced to the NEXT template key at the same indentation, not a
    # fixed window: a 6000-character slice ran past the end of this
    # template into the next one and picked up its variables (and, on the
    # first run, raised outright). CLAUDE.md's rule about fixed windows,
    # one file along.
    i = src.index('    "venue_unfinalized_picks": {')
    nxt = re.search(r'\n    "[a-z0-9_]+": \{', src[i + 10:])
    block = src[i:i + 10 + nxt.start()] if nxt else src[i:]
    body_vars = set(re.findall(r"\{\{(\w+)\}\}", block))
    js = io.open(os.path.join(ROOT, "app/static/js/admin-templates.js"),
                 encoding="utf-8").read()
    m = re.search(r"venue_unfinalized_picks:\s*'([^']*)'", js)
    assert m, "no TEMPLATE_VARS hint for the new template"
    hint_vars = set(re.findall(r"\{\{(\w+)\}\}", m.group(1)))
    assert hint_vars == body_vars, (
        "the admin hint and the template body disagree about the "
        "variables: hint=%s body=%s" % (sorted(hint_vars),
                                        sorted(body_vars)))


def test_the_sender_consults_the_template_rather_than_hardcoding():
    """`_render_template` keeps the inline body as the fresh-database
    fallback only -- the rule `tests/test_a_suspension_that_actually_
    suspends.py` section 12 enforces for this module."""
    src = io.open(os.path.join(ROOT, "backend/payout_scheduler.py"),
                  encoding="utf-8").read()
    i = src.index("def remind_unfinalized_picks")
    # It is currently the last function in the module, so there may be no
    # following `\ndef ` to slice to.
    nxt = src.find("\ndef ", i + 10)
    body = src[i:nxt if nxt > 0 else len(src)]
    assert "_render_template(" in body, (
        "the sender writes its own email instead of reading the template")
    assert '"venue_unfinalized_picks"' in body


# ── and the pick now outlives the gig's start ───────────────────────────

def _wl_count(db, gig_id):
    return db.execute(text("SELECT COUNT(*) FROM gig_waitlist "
                           "WHERE gig_id = :g"), {"g": gig_id}).scalar()


def test_the_pick_survives_the_started_gig_sweep(db, board, monkeypatch):
    """It used to die at the gig's start, two days before
    `_prune_expired_unbooked_gigs` removes the gig itself -- leaving a
    passed night on the calendar with no trace of what was arranged."""
    import backend.scheduler as sched
    _night(db, 7117, _d(-1))

    class _NoClose:
        def __init__(self, inner): self._inner = inner
        def close(self): pass
        def __getattr__(self, n): return getattr(self._inner, n)

    monkeypatch.setattr(sched, "_raw_db_conn",
                        lambda: _NoClose(db.connection().connection))
    sched._run_started_gig_waitlist_cleanup()
    assert _wl_count(db, 7117) == 1, (
        "the pick was deleted when the gig started; the venue's record of "
        "who they had chosen is gone two days before the gig row is")


def test_the_pick_survives_the_hourly_expiry_sweep(db, board, monkeypatch):
    import backend.scheduler as sched
    _night(db, 7118, _d(-1))
    monkeypatch.setattr(sched, "SessionLocal", lambda: db, raising=False)
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    sched.process_waitlist_expirations()
    assert _wl_count(db, 7118) == 1, (
        "the hourly waitlist expiry deleted the pick")


def test_a_filled_night_still_has_its_waitlist_swept(db, board, monkeypatch):
    """The other direction, and the reason this is scoped to UNFILLED
    nights: once a slot is booked the waitlist data really is spent, and
    keeping it would pile rows onto every past booked gig forever."""
    import backend.scheduler as sched
    _night(db, 7119, _d(-1), booked_slot=True)

    class _NoClose:
        def __init__(self, inner): self._inner = inner
        def close(self): pass
        def __getattr__(self, n): return getattr(self._inner, n)

    monkeypatch.setattr(sched, "_raw_db_conn",
                        lambda: _NoClose(db.connection().connection))
    sched._run_started_gig_waitlist_cleanup()
    assert _wl_count(db, 7119) == 0, (
        "a booked night kept its waitlist rows, which accumulate on every "
        "past gig -- these sweeps exist for exactly that")
