"""Both update emails are weekly, Monday morning, on the reader's own clock.

2026-12-01, the owner, after the pick reminder shipped: *"Then, verify that we
are not spamming the venue user every night with an update email, that's too
much. ONce a week, update on things, like the artist gets, gigs coming up over
the next month, and, a list of gigs that are unpublished or unbooked depending
on the venue user setting would be good to add. Do this just like the artist
update email...although I think the artist get's one daily. if so, let's back
this down to once per week also, MOnday morning at 6am is a good time like the
others, send the update emails to artists and venue users."*

He was right about the artist digest: `send_daily_artist_digest` fired every
morning at the artist's own 6am. The venue had no such email at all, so
"verify we are not spamming them" came out clean and the answer to the real
question was that nobody was telling them anything.

Three things this file is here to hold down, because each failed silently in
a different way the first time somebody wrote something like it:

**Once a week means once.** The venue send is claimed by an atomic
`INSERT OR IGNORE` on `venue_digest_log`'s `UNIQUE(venue_id, week)` taken
BEFORE the mail goes out, and the artist send's duplicate guard widened from
"sent today" to "sent in the last 6 days". Without the second one the Tuesday
catch-up tick mails a second copy to everyone who got Monday's, which is
exactly the bombardment going weekly was meant to end -- and it is invisible
inside a single run, so `test_the_catch_up_day_does_not_send_a_second_copy`
is the one that catches it.

**Monday at 6am is the READER's Monday.** This droplet runs UTC, which is
already Monday for eight hours of every US Sunday evening, so an hour and a
weekday read off the process clock are the wrong ones for every US venue.

**The gate must not be `hour ==`.** `send_availability_reminders` learned
this on 2026-10-05: one qualifying tick per week means a restart, or an
exception in an earlier job in the same run, skips the whole week with
nothing logged anywhere. So the hour is `>=` with a one-day tail, and the
claim is what stops repeats.
"""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

import backend.scheduler as sched
import backend.services.open_gig_digest as ogd
import backend.services.venue_digest as vd
from backend.services.venue_clock import VenueClock
from tests.conftest import create_real_table

#: Monday 2026-06-15, 15:00 UTC == 08:00 Pacific. Fixed so neither gate
#: depends on the hour the suite runs, and chosen in the afternoon UTC so
#: the UTC date and the venue date agree -- the disagreeing case gets its
#: own test rather than contaminating every other one.
MON_8AM_PT = datetime(2026, 6, 15, 15, 0, 0, tzinfo=timezone.utc)
PT_TODAY = "2026-06-15"

VENUE = 61          # artist_books
HAND = 62           # venue_books
ZONELESS = 63


def _d(days, base=PT_TODAY):
    return (datetime.strptime(base, "%Y-%m-%d")
            + timedelta(days=days)).strftime("%Y-%m-%d")


def _raw(db):
    """The session's DBAPI connection with `sqlite3.Row`, as production has.

    `backend.db.get_db_connection` sets it, and this module indexes some
    rows by name; `.connection` is a pool PROXY, so `row_factory` has to go
    on `dbapi_connection` or it assigns an attribute nothing reads.
    """
    fairy = db.connection().connection
    raw = getattr(fairy, "dbapi_connection", fairy)
    raw.row_factory = sqlite3.Row
    return raw


@pytest.fixture
def world(db):
    # `constraints=True` because UNIQUE(venue_id, week) IS the subject of the
    # once-a-week tests -- a fixture table without it would let the claim
    # insert twice and every one of them would pass vacuously.
    create_real_table(db, "venue_digest_log", constraints=True)
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (61, 'V', 'Owner', 'owner@v.test', 'h'),
               (62, 'V', 'Manager', 'mgr@v.test', 'h'),
               (63, 'A', 'Owner', 'act@a.test', 'h'),
               (64, 'H', 'Owner', 'hand@v.test', 'h'),
               (65, 'Z', 'Owner', 'zone@v.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone,
                            booking_mode)
        VALUES (:v, 61, 'The Open Room', 'Ventura', 'CA',
                'America/Los_Angeles', 'artist_books'),
               (:h, 64, 'The Curated Room', 'Shawnee', 'KS',
                'America/Chicago', 'venue_books')"""),
        {"v": VENUE, "h": HAND})
    db.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('venue', :v, 62, 'member')"""), {"v": VENUE})
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (61, 63, 'The Act', 'Ventura', 'CA', 'Live Band')"""))
    db.commit()
    return db


def _night(db, gig_id, date, venue_id=VENUE, draft=0, booked_artist=None,
           pay=300, slot_pay=None, deal_type=None, picked_unsent=False,
           status="open"):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_draft, is_multi_slot, artist_type)
        VALUES (:g, :v, :d, '19:00', '23:00', :p, :s, :dr, 1, 'Live Band')"""),
        {"g": gig_id, "v": venue_id, "d": date, "p": pay, "s": status,
         "dr": draft})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id, deal_type)
        VALUES (:sid, :g, 1, '19:00', '23:00', :sp, :st, :aid, :dt)"""),
        {"sid": gig_id * 10 + 1, "g": gig_id,
         "sp": slot_pay if slot_pay is not None else pay,
         "st": "booked" if booked_artist else "open",
         "aid": booked_artist, "dt": deal_type})
    if picked_unsent:
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, offer_sent,
                                      picked_slot_id, finalized_at)
            VALUES (:g, 61, 'availability', 0, :sid, NULL)"""),
            {"g": gig_id, "sid": gig_id * 10 + 1})
    db.commit()


@pytest.fixture
def mail(monkeypatch):
    """Nothing leaves. Returns (to, subject, body, kwargs)."""
    out = []
    monkeypatch.setattr(
        sched, "send_email",
        lambda cfg, to, subj, body, **k: (out.append((to, subj, body, k))
                                          or True))
    return out


def _clock(db, now=MON_8AM_PT):
    return VenueClock(conn=_raw(db), now=now)


def _send(db, now=MON_8AM_PT, **kw):
    return vd.send_weekly_venue_digest(
        _raw(db), smtp_config={"username": "x"}, clock=_clock(db, now), **kw)


# ── which list the venue gets, and why it depends on the mode ────────────

def test_an_artist_books_venue_hears_that_nobody_has_booked(world):
    """The owner's "unbooked": the night is out there and visible, so the
    row says so rather than implying the venue has something to do."""
    _night(world, 6101, _d(10))
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert [g["date"] for g in data["open"]] == [_d(10)]
    assert data["unpicked"] == []
    assert "nobody has booked" in vd.render_attention(data).lower()


def test_a_venue_books_venue_hears_that_nobody_is_PICKED(world):
    """Same empty night, completely different sentence, because nothing
    comes to it on its own: `block_direct_booking` 409s every artist, the
    blasts and the 6am digest are gated off, and `finalize` only iterates
    nights that have a pick."""
    _night(world, 6201, _d(10), venue_id=HAND)
    data = vd.gather(_raw(world), HAND, _d(0))
    assert [g["date"] for g in data["unpicked"]] == [_d(10)]
    assert data["open"] == []
    html = vd.render_attention(data).lower()
    assert "nobody picked yet" in html
    assert "booked" not in html, (
        "an artist_books sentence reached a hand-booking venue")


def test_a_pick_nobody_sent_is_its_own_row(world):
    """The night that looks handled and is just as shut."""
    _night(world, 6202, _d(10), venue_id=HAND, picked_unsent=True)
    data = vd.gather(_raw(world), HAND, _d(0))
    assert [g["date"] for g in data["unsent_picks"]] == [_d(10)]
    assert data["unpicked"] == [], "counted twice"
    assert "offer never sent" in vd.render_attention(data).lower()


def test_a_draft_is_listed_whichever_mode_the_venue_is_on(world):
    """Unpublished is unpublished: no artist can see it either way."""
    for vid, today in ((VENUE, PT_TODAY), (HAND, _d(0))):
        _night(world, 6300 + vid, _d(10), venue_id=vid, draft=1)
        data = vd.gather(_raw(world), vid, today)
        assert len(data["drafts"]) == 1, vid
        assert "not published" in vd.render_attention(data).lower()


def test_the_mode_note_says_what_happens_to_those_nights(world):
    """The expensive instinct to correct, same as the 11-30 send paths: a
    venue that believes an unpicked night opens itself up to whoever books
    first will leave it alone."""
    _night(world, 6204, _d(10), venue_id=HAND)
    hand = vd.build(_raw(world), HAND, _d(0))["variables"]["mode_note"]
    assert "cannot book your dates directly" in hand
    _night(world, 6104, _d(10))
    open_room = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]["mode_note"]
    assert "can book it themselves" in open_room
    assert hand != open_room


# ── what's coming up ─────────────────────────────────────────────────────

def test_the_booked_list_names_the_act_and_its_own_pay(world):
    _night(world, 6105, _d(5), booked_artist=61, pay=300, slot_pay=450)
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert len(data["booked"]) == 1
    html = vd.render_upcoming(data)
    assert "The Act" in html
    assert "$450.00" in html, (
        "the gig's figure was quoted over the booked slot's own: " + html)


def test_pay_has_three_states_in_the_list(world):
    """NULL is TBD, 0 is a charity night, a figure is a figure. `float(x or
    0)` collapses the first two into the one answer wrong for both."""
    _night(world, 6106, _d(5), booked_artist=61, pay=None, slot_pay=None)
    _night(world, 6107, _d(6), booked_artist=61, pay=0, slot_pay=0)
    html = vd.render_upcoming(vd.gather(_raw(world), VENUE, PT_TODAY))
    assert "TBD" in html and "Free" in html, html
    assert "$0.00" not in html


def test_a_door_night_is_not_given_a_flat_figure(world):
    """"$50 guarantee + 30% of door" advertised as a flat "$120.00" is a
    documented past bug on four other surfaces."""
    _night(world, 6108, _d(5), booked_artist=61, deal_type="door")
    html = vd.render_upcoming(vd.gather(_raw(world), VENUE, PT_TODAY))
    assert "Door deal" in html, html


def test_the_window_is_the_next_thirty_days(world):
    _night(world, 6109, _d(29), booked_artist=61)
    _night(world, 6110, _d(31), booked_artist=61)
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert [g["date"] for g in data["booked"]] == [_d(29)]


def test_a_night_already_past_is_not_in_it(world):
    _night(world, 6111, _d(-3), booked_artist=61)
    assert vd.gather(_raw(world), VENUE, PT_TODAY)["booked"] == []


def test_a_cancelled_night_is_not_in_it(world):
    _night(world, 6112, _d(5), status="cancelled")
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert vd.attention_count(data) == 0


# ── when it fires ────────────────────────────────────────────────────────

def test_it_fires_on_the_configured_weekday(world):
    assert VENUE in vd.due_venues(_raw(world), 6, 0, clock=_clock(world))


def test_it_does_not_fire_two_days_later(world):
    """The catch-up tail is one day. A weekly update arriving on Wednesday
    is not the weekly update."""
    wed = MON_8AM_PT + timedelta(days=2)
    assert vd.due_venues(_raw(world), 6, 0, clock=_clock(world, wed)) == []


def test_it_does_fire_the_day_after_in_case_monday_was_lost(world):
    """`send_availability_reminders`' lesson: one qualifying tick a week is
    lost entirely to a restart, with nothing logged anywhere."""
    tue = MON_8AM_PT + timedelta(days=1)
    assert VENUE in vd.due_venues(_raw(world), 6, 0,
                                  clock=_clock(world, tue))


def test_it_does_not_fire_before_the_hour(world):
    """Monday 11:00 UTC is 04:00 Pacific."""
    early = datetime(2026, 6, 15, 11, 0, 0, tzinfo=timezone.utc)
    assert VENUE not in vd.due_venues(_raw(world), 6, 0,
                                      clock=_clock(world, early))


def test_the_hour_is_at_or_past_and_not_equal_to(world):
    """An `== hour` gate is the shape that loses a whole week."""
    late = datetime(2026, 6, 15, 22, 0, 0, tzinfo=timezone.utc)   # 15:00 PT
    assert VENUE in vd.due_venues(_raw(world), 6, 0,
                                  clock=_clock(world, late))


def test_monday_is_the_venues_monday_and_not_the_droplets(world):
    """Sunday 23:30 Pacific is already MONDAY in UTC, which is what this
    droplet would have answered. The Kansas venue is an hour further on and
    must not fire either."""
    sun_late = datetime(2026, 6, 15, 6, 30, 0, tzinfo=timezone.utc)
    due = vd.due_venues(_raw(world), 6, 0, clock=_clock(world, sun_late))
    assert due == [], (
        "a venue whose own clock still says Sunday was treated as due: %r"
        % due)


def test_a_venue_with_no_readable_zone_is_not_skipped_for_ever(world):
    """`VenueClock.wall_time` answers "00:00" with no zone -- correct for
    "has tonight's set started", and never `>= 6`. Reusing it here would
    skip such a venue on the day, on the catch-up day, and every week
    after, which is the under-inclusive failure that silently sends nobody
    anything."""
    world.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, timezone, state,
                            booking_mode)
        VALUES (:z, 65, 'The Nowhere Room', NULL, NULL, 'artist_books')"""),
        {"z": ZONELESS})
    world.commit()
    today, wall = vd.venue_now(_raw(world), ZONELESS)
    assert wall != "00:00", (
        "the no-zone venue fell back to a time no set has reached")


# ── once a week means once ───────────────────────────────────────────────

def test_two_runs_in_one_week_send_one_email(world, mail):
    _night(world, 6113, _d(5), booked_artist=61)
    assert _send(world) == 1
    first = len(mail)
    assert first == 2, "one per venue USER: %r" % [m[0] for m in mail]
    assert _send(world) == 0, "the second run sent again"
    assert len(mail) == first


def test_the_catch_up_day_does_not_send_a_second_copy(world, mail):
    """The one that only a two-run test catches, and the exact bombardment
    the owner asked to avoid: the Tuesday tail exists for a lost Monday,
    not for a second helping."""
    _night(world, 6114, _d(5), booked_artist=61)
    assert _send(world) == 1
    tue = MON_8AM_PT + timedelta(days=1)
    assert _send(world, now=tue) == 0
    assert len({m[0] for m in mail}) == 2


def test_next_week_it_sends_again(world, mail):
    # Far enough out to still be inside next Monday's 30-day window -- a
    # night five days away is in the PAST by then, and a build with nothing
    # to say would make this pass for the wrong reason.
    _night(world, 6115, _d(20), booked_artist=61)
    assert _send(world) == 1
    nxt = MON_8AM_PT + timedelta(days=7)
    assert _send(world, now=nxt) == 1, "the week never rolled over"
    assert len(mail) == 4
    assert world.execute(text(
        "SELECT COUNT(DISTINCT week) FROM venue_digest_log")).scalar() == 2


def test_the_week_is_claimed_before_anything_is_mailed(world, monkeypatch):
    """A crash between the claim and the send costs this venue one week.
    The other order risks two emails, and two is the complaint."""
    _night(world, 6116, _d(5), booked_artist=61)
    monkeypatch.setattr(sched, "send_email",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("smtp down")))
    vd.send_weekly_venue_digest(_raw(world), smtp_config={"username": "x"},
                                clock=_clock(world))
    rows = world.execute(text(
        "SELECT venue_id, week FROM venue_digest_log")).fetchall()
    assert len(rows) == 1, "the claim was not taken: %r" % (rows,)
    assert _send(world) == 0, "a failed send left the week open to a retry"


# ── a quiet week, and who gets it ────────────────────────────────────────

def test_a_quiet_week_is_silent(world, mail):
    """Nothing booked and nothing outstanding sends nothing. An email that
    says "0 and 0" teaches you to stop opening it, and then the one that
    matters goes unread with the rest."""
    assert _send(world) == 0
    assert mail == []
    assert world.execute(text(
        "SELECT COUNT(*) FROM venue_digest_log")).scalar() == 0, (
        "a silent week burned the claim")


def test_every_venue_user_gets_it_paired_with_their_own_id(world, mail):
    """The id is not a label on a log line: `user_has_email_enabled(user_id,
    type)` decides whether the mail is sent at all, and the unsubscribe
    header is per person. A loop that varies the address while passing the
    owner's id answers for people it never asked."""
    _night(world, 6117, _d(5), booked_artist=61)
    _send(world)
    by_addr = {m[0]: m[3] for m in mail}
    assert set(by_addr) == {"owner@v.test", "mgr@v.test"}
    assert by_addr["owner@v.test"]["unsub_user_id"] == 61
    assert by_addr["mgr@v.test"]["unsub_user_id"] == 62
    assert by_addr["mgr@v.test"]["unsub_type"] == vd.NOTIFICATION_TYPE


def test_one_user_opting_out_does_not_silence_their_colleague(world, mail):
    _night(world, 6118, _d(5), booked_artist=61)
    world.execute(text("""INSERT INTO email_preferences
            (user_id, notification_type, enabled) VALUES (61, :t, 0)"""),
        {"t": vd.NOTIFICATION_TYPE})
    world.commit()
    _send(world)
    assert [m[0] for m in mail] == ["mgr@v.test"], [m[0] for m in mail]


def test_it_carries_the_template_key_for_the_email_log(world, mail):
    """Without it every one of these lands in the admin Email Log as "—"."""
    _night(world, 6119, _d(5), booked_artist=61)
    _send(world)
    assert mail[0][3]["template_key"] == vd.TEMPLATE_KEY


# ── the template, and the two positive flags ─────────────────────────────

def test_the_sender_supplies_every_variable_the_template_declares(world):
    """A hint or a body naming a variable the sender does not supply mails
    as a literal `{{tag}}`."""
    import re
    from backend.email_templates import TEMPLATES
    _night(world, 6120, _d(5), booked_artist=61)
    supplied = set(vd.build(_raw(world), VENUE, PT_TODAY)["variables"])
    t = TEMPLATES[vd.TEMPLATE_KEY]
    declared = set(re.findall(r"\{\{[#/]?(\w+)\}\}", t["body"] + t["subject"]))
    assert declared <= supplied, declared - supplied


def test_the_empty_section_flags_are_falsy_not_the_string_zero(world):
    """There is no `{{^var}}` inverted pass, and `{{#booked_count}}` would
    not work either: the count is a STRING, so "0" is truthy to the
    renderer and the empty section would stay open on exactly the week it
    should close."""
    _night(world, 6121, _d(5))            # a gap, nothing booked
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    assert v["booked_count"] == "0"
    assert not v["has_booked"], "an empty Coming Up section would render"
    assert v["has_gaps"]
    rendered = sched.render_template(TEMPLATES_BODY(), v)
    assert "Coming up" not in rendered
    assert "Still without an artist" in rendered


def TEMPLATES_BODY():
    from backend.email_templates import TEMPLATES
    return TEMPLATES[vd.TEMPLATE_KEY]["body"]


def test_the_composed_html_is_not_escaped_by_the_renderer(world):
    """`upcoming_html` / `gaps_html` end in `_html`, which is how
    `email_html_safe.HTML_SAFE_SUFFIXES` tells all four renderers the value
    is already markup. Get that wrong and the venue is mailed literal
    `&lt;table&gt;`."""
    _night(world, 6122, _d(5), booked_artist=61)
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    rendered = sched.render_template(TEMPLATES_BODY(), v)
    assert "&lt;table" not in rendered
    assert "The Act" in rendered


def test_an_artist_name_inside_the_table_is_still_escaped(world):
    """Membership in the safe list means "this string is already safe", not
    "escaping is optional" -- so the composer escapes every value it puts
    inside the markup."""
    world.execute(text("UPDATE artists SET name = :n WHERE id = 61"),
                  {"n": '<img src=x onerror=alert(1)>'})
    world.commit()
    _night(world, 6123, _d(5), booked_artist=61)
    html = vd.render_upcoming(vd.gather(_raw(world), VENUE, PT_TODAY))
    assert "<img" not in html
    assert "&lt;img" in html


# ── the artist digest, backed down to the same beat ──────────────────────

def _artist_due(db, now, hour=6):
    """`_due_users_live` reads the real clock, so the test moves it."""
    import backend.services.open_gig_digest as m
    real = m.datetime

    class _Clock(real):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    m.datetime = _Clock
    try:
        return m._due_users_live(_raw(db), hour, m._digest_weekday(_raw(db)))
    finally:
        m.datetime = real


def test_the_artist_digest_is_weekly_by_default(world):
    assert ogd._digest_weekday(_raw(world)) == 0, (
        "the default is Monday; `daily` has to be asked for")


def test_daily_is_still_available_as_the_revert(world):
    world.execute(text("""INSERT INTO platform_settings
            (setting_key, setting_value) VALUES
            ('open_gig_digest_frequency', 'daily')"""))
    world.commit()
    assert ogd._digest_weekday(_raw(world)) is None


def test_an_unreadable_frequency_setting_stays_weekly(world):
    world.execute(text("""INSERT INTO platform_settings
            (setting_key, setting_value) VALUES
            ('weekly_digest_weekday', 'whenever')"""))
    world.commit()
    assert ogd._digest_weekday(_raw(world)) == 0


def test_the_artist_is_due_on_monday_and_not_on_wednesday(world):
    assert 63 in _artist_due(world, MON_8AM_PT)
    assert _artist_due(world, MON_8AM_PT + timedelta(days=2)) == []


def test_the_artist_hour_is_at_or_past_too(world):
    early = datetime(2026, 6, 15, 11, 0, 0, tzinfo=timezone.utc)   # 04:00 PT
    assert 63 not in _artist_due(world, early)
    late = datetime(2026, 6, 15, 23, 0, 0, tzinfo=timezone.utc)    # 16:00 PT
    assert 63 in _artist_due(world, late)


def test_a_daily_digest_keeps_the_equal_hour_gate(world):
    """On a daily beat `>=` would mail everybody at whatever hour the
    process happened to come up."""
    import backend.services.open_gig_digest as m
    real = m.datetime
    late = datetime(2026, 6, 15, 23, 0, 0, tzinfo=timezone.utc)

    class _Clock(real):
        @classmethod
        def now(cls, tz=None):
            return late.astimezone(tz) if tz else late.replace(tzinfo=None)

    m.datetime = _Clock
    try:
        assert m._due_users_live(_raw(world), 6, None) == []
    finally:
        m.datetime = real


def _artist_digest_setup(db):
    """What `send_daily_artist_digest` needs to get past its own front door,
    plus the configured weekday set to whatever weekday it really is today.

    Returns the real UTC date. The weekday is matched to reality on purpose:
    the sender snapshots its send with SQL `CURRENT_TIMESTAMP`, which no
    Python patch can reach, so the duplicate guard can only be exercised
    honestly if the patched "digest day" is the real one.
    """
    create_real_table(db, "artist_external_gigs", "artist_showcases",
                      "artist_email_digest_snapshot",
                      "artist_email_digest_queue")
    db.execute(text("UPDATE artists SET latitude = 34.27, longitude = -119.22 "
                    "WHERE id = 61"))
    real_today = datetime.now(timezone.utc).date()
    for key, value in (("open_gig_daily_digest_enabled", "true"),
                       ("open_gig_daily_digest_hour", "6"),
                       ("weekly_digest_weekday", str(real_today.weekday()))):
        db.execute(text("""INSERT INTO platform_settings
                (setting_key, setting_value) VALUES (:k, :v)"""),
            {"k": key, "v": value})
    db.commit()
    return real_today


# ── the artist digest, end to end, twice ─────────────────────────────────

def test_the_artist_catch_up_day_does_not_send_a_second_copy(world,
                                                             monkeypatch):
    """The mutation that survived the first draft of this file.

    Widening the duplicate guard from "sent today" to "sent in the last 6
    days" is the whole of what makes the artist digest weekly rather than
    "weekly, plus a second one on Tuesday" -- and the two are
    indistinguishable inside a single run, which is why this drives the real
    sender twice.

    **Anchored to the REAL clock on purpose.** The sender snapshots its send
    with SQL `CURRENT_TIMESTAMP`, which no Python patch can reach -- so the
    gig dates are built from the real UTC date (to fall inside
    `_fetch_artist_booked_gigs_live`'s own un-injectable 28-day window) and
    the configured weekday is set to whatever weekday it really is. The
    patched clock then only moves the DAY-OF-WEEK gate: run one on the
    digest day, run two on the catch-up day after it. Pin the dates instead
    and this passes vacuously for five days out of seven.
    """
    real_today = _artist_digest_setup(world)
    # Something for the digest to be about: a night this act is booked on.
    soon = (real_today + timedelta(days=9)).strftime("%Y-%m-%d")
    _night(world, 6401, soon, booked_artist=61)
    world.commit()

    sent = []
    monkeypatch.setattr(
        ogd, "send_email_hook", None, raising=False)
    import backend.scheduler as _s
    monkeypatch.setattr(_s, "send_email",
                        lambda cfg, to, subj, body, **k: (sent.append(to)
                                                          or True))

    real_dt = ogd.datetime

    def _at(instant):
        class _Clock(real_dt):
            @classmethod
            def now(cls, tz=None):
                return (instant.astimezone(tz) if tz
                        else instant.replace(tzinfo=None))
        ogd.datetime = _Clock

    raw = _raw(world)
    try:
        day_one = datetime.combine(real_today, datetime.min.time(),
                                   tzinfo=timezone.utc) + timedelta(hours=15)
        _at(day_one)
        assert ogd.send_daily_artist_digest(raw, {"username": "x"}) == 1, (
            "the weekly digest did not go out on its own day")
        assert sent == ["act@a.test"], sent

        _at(day_one + timedelta(days=1))
        again = ogd.send_daily_artist_digest(raw, {"username": "x"})
        assert again == 0, (
            "the catch-up tick sent a SECOND copy -- the duplicate guard is "
            "still per-day, so 'weekly' means twice")
        assert sent == ["act@a.test"], sent
    finally:
        ogd.datetime = real_dt


def test_the_artist_digest_does_go_out_on_the_catch_up_day_if_monday_was_lost(
        world, monkeypatch):
    """The other half: the tail has to actually work, or a restart during
    the digest hour costs everyone the whole week."""
    real_today = _artist_digest_setup(world)
    soon = (real_today + timedelta(days=9)).strftime("%Y-%m-%d")
    _night(world, 6402, soon, booked_artist=61)
    world.commit()

    sent = []
    import backend.scheduler as _s
    monkeypatch.setattr(_s, "send_email",
                        lambda cfg, to, subj, body, **k: (sent.append(to)
                                                          or True))
    real_dt = ogd.datetime
    tue = (datetime.combine(real_today, datetime.min.time(),
                            tzinfo=timezone.utc)
           + timedelta(days=1, hours=15))

    class _Clock(real_dt):
        @classmethod
        def now(cls, tz=None):
            return tue.astimezone(tz) if tz else tue.replace(tzinfo=None)

    ogd.datetime = _Clock
    try:
        assert ogd.send_daily_artist_digest(_raw(world),
                                            {"username": "x"}) == 1
        assert sent == ["act@a.test"], sent
    finally:
        ogd.datetime = real_dt


def test_a_hidden_venue_is_not_told_its_nights_are_visible(world):
    """`is_live = 0` keeps the venue out of public search, the artist
    calendar, both blasts and the 6am digest -- so the `artist_books`
    sentence ("visible to artists in range") describes nothing at all for
    them. An accurate-sounding sentence saying the opposite of the truth is
    worse than silence."""
    world.execute(text("UPDATE venues SET is_live = 0 WHERE id = :v"),
                  {"v": VENUE})
    world.commit()
    _night(world, 6130, _d(10))
    note = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]["mode_note"]
    assert "visible to artists in range" not in note
    assert "HIDDEN" in note, note


def test_the_no_config_fallback_builds_the_shape_send_email_wants(world,
                                                                 monkeypatch):
    """Two helpers answer "what are the SMTP settings" with different shapes.

    `scheduler.get_smtp_settings` returns the BUILT config
    (`username`/`password`/`server`/`port`/`from_email`) that
    `scheduler.send_email` reads; `payout_scheduler._get_smtp_settings`
    returns the raw `platform_settings` rows that ITS own transport reads.
    This module mails through the first, so its no-config fallback has to
    use the first -- the other way round is `KeyError: 'username'`, and the
    wired scheduler path never passes None, so only an admin force-send or a
    one-off script would ever have hit it (one did, 2026-12-01).
    """
    _night(world, 6140, _d(5), booked_artist=61)
    world.execute(text("""INSERT INTO platform_settings
            (setting_key, setting_value)
            VALUES ('platform_email', 'booking@gigsfill.test')"""))
    world.commit()
    seen = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k: (seen.append(cfg)
                                                          or True))
    # No smtp_config at all: the fallback has to produce a usable one.
    vd.send_weekly_venue_digest(_raw(world), clock=_clock(world))
    assert seen, "nothing was mailed, so the fallback was never exercised"
    for key in ("username", "password", "server", "port", "from_email"):
        assert key in seen[0], f"the fallback config has no {key!r}"
    assert seen[0]["username"] == "booking@gigsfill.test"
