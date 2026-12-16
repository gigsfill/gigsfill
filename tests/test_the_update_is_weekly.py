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



def _send_only(db, venue_id, now=MON_8AM_PT, **kw):
    """Send, with every OTHER venue's week already claimed.

    Since 2026-12-01 a venue with an EMPTY calendar gets an email too, so
    the fixture's second venue sends on every run and a bare `== 1` counts
    something these tests are not about. Claiming the others first keeps
    the assertion on the venue under test.
    """
    raw = _raw(db)
    clock = _clock(db, now)
    for other in (VENUE, HAND):
        if other != venue_id:
            vd._claim_week(raw, other, vd.iso_week(raw, other, clock=clock))
    return vd.send_weekly_venue_digest(
        raw, smtp_config={"username": "x"}, clock=clock, **kw)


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
    assert _send_only(world, VENUE) == 1
    first = len(mail)
    assert first == 2, "one per venue USER: %r" % [m[0] for m in mail]
    assert _send(world) == 0, "the second run sent again"
    assert len(mail) == first


def test_the_catch_up_day_does_not_send_a_second_copy(world, mail):
    """The one that only a two-run test catches, and the exact bombardment
    the owner asked to avoid: the Tuesday tail exists for a lost Monday,
    not for a second helping."""
    _night(world, 6114, _d(5), booked_artist=61)
    assert _send_only(world, VENUE) == 1
    tue = MON_8AM_PT + timedelta(days=1)
    assert _send_only(world, VENUE, now=tue) == 0
    assert len({m[0] for m in mail}) == 2


def test_next_week_it_sends_again(world, mail):
    # Far enough out to still be inside next Monday's 30-day window -- a
    # night five days away is in the PAST by then, and a build with nothing
    # to say would make this pass for the wrong reason.
    _night(world, 6115, _d(20), booked_artist=61)
    assert _send_only(world, VENUE) == 1
    nxt = MON_8AM_PT + timedelta(days=7)
    assert _send_only(world, VENUE, now=nxt) == 1, "the week never rolled over"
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
        "SELECT venue_id, week FROM venue_digest_log WHERE venue_id = :v"),
        {"v": VENUE}).fetchall()
    assert len(rows) == 1, "the claim was not taken: %r" % (rows,)
    assert _send(world) == 0, "a failed send left the week open to a retry"


# ── a quiet week, and who gets it ────────────────────────────────────────

def test_a_quiet_week_is_NOT_silent_for_a_venue_either(world, mail):
    """This test used to assert the opposite, and it was right at the time:
    *"an email that says 0 and 0 teaches you to stop opening it"*.

    The owner reversed it on 2026-12-01, for the venue the same way he had
    for the artist: *"venue user should also get a weekly update email even
    if nothing happening...again, keep gigsfill in front of them"*. So the
    rule is now reach, not reporting, and `services/daily_digest.py` is the
    only one of the three where silence stands -- it mails one operator.
    Kept as a renamed test rather than deleted, because the old rule is
    still the right instinct and the reason it was overridden is worth
    finding here.
    """
    assert _send(world) == 2, "both venues have empty calendars"
    assert sorted(m[0] for m in mail) == ["hand@v.test", "mgr@v.test",
                                          "owner@v.test"], [m[0] for m in mail]
    for m in mail:
        assert "Nothing on the calendar" in m[1], m[1]
    assert world.execute(text(
        "SELECT COUNT(*) FROM venue_digest_log")).scalar() == 2, (
        "the week was not claimed, so the next tick would send again")


def test_every_venue_user_gets_it_paired_with_their_own_id(world, mail):
    """The id is not a label on a log line: `user_has_email_enabled(user_id,
    type)` decides whether the mail is sent at all, and the unsubscribe
    header is per person. A loop that varies the address while passing the
    owner's id answers for people it never asked."""
    _night(world, 6117, _d(5), booked_artist=61)
    _send(world)
    by_addr = {m[0]: m[3] for m in mail
               if m[0] in ("owner@v.test", "mgr@v.test")}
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
    mine = [m[0] for m in mail if m[0] in ("owner@v.test", "mgr@v.test")]
    assert mine == ["mgr@v.test"], mine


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
    assert "Still to fill" in rendered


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


def test_the_venue_headings_name_the_window_not_the_week(world):
    """It is SENT weekly and REPORTS 30 days, and the first draft's "Your
    week at ..." said the first about the second. The owner: *"venue update
    says Your week at...but then says the next 30 days...change wording."*
    The cadence gets a sentence of its own instead."""
    from backend.email_templates import TEMPLATES
    t = TEMPLATES[vd.TEMPLATE_KEY]
    assert "Your week" not in t["subject"], t["subject"]
    assert "Your week" not in t["body"]
    assert "{{window_days}}" in t["subject"], (
        "the subject should name the window it covers")
    assert "every Monday" in t["body"], (
        "nothing tells the reader how often this arrives")

    # And the fallback, which is what a fresh database mails, says the same.
    _night(world, 6150, _d(5), booked_artist=61)
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    subject, body = vd._render(_raw(world), v)
    assert "Your week" not in subject and "Your week" not in body
    assert "30 days" in subject, subject


# ── a quiet week is silent for a VENUE and not for an ARTIST ─────────────

def test_an_artist_with_nothing_still_hears_from_us(world, monkeypatch):
    """2026-12-01, the owner: *"should we send a weekly update also, even
    when nothing is booked? ... this way all artists see gigsfill weekly
    even if not using it."*

    Deliberately the opposite rule from the venue's update and from
    `services/daily_digest.py`, where a quiet period is silent. Those go to
    one operator and to a venue looking at its own calendar; this one is
    reach, to artists who would otherwise never hear from the platform.
    """
    _artist_digest_setup(world)           # no gigs at all for this act
    sent = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k:
                            (sent.append((to, subj, body, k)) or True))
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert built["ok"] is True, built.get("reason")
    assert built.get("quiet") is True
    assert "Nothing new" in built["body"] or "no open gigs" in built["body"].lower()


def test_a_quiet_artist_week_is_still_silent_on_the_daily_beat(world):
    """`allow_empty` is only passed when a weekday is configured. An empty
    email every single morning is a different product."""
    _artist_digest_setup(world)
    built = ogd.build_digest_for_user(_raw(world), 63)        # the default
    assert built["ok"] is False
    assert built["reason"] == "nothing to send"


def test_the_quiet_week_email_points_at_the_recommend_button(world):
    """The owner's own ask, and the two things the copy must not do: name
    artists as the thing being recommended (a venue signup is the only one
    affiliate credit has ever followed), or promise a commission (the
    affiliate program is retired behind a switch)."""
    _artist_digest_setup(world)
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    body = built["body"]
    assert "Recommend GigsFill" in body
    assert "under your name in the top right" in body, (
        "it has to say WHERE the button is")
    assert "commission" not in body.lower(), (
        "the affiliate program is paused; this must not promise a cut")
    low = body.lower()
    assert "recommend" in low and "venue" in low
    assert "or artists" not in low and "or an artist" not in low


def test_a_populated_digest_carries_the_recommend_block_too(world):
    """"add a reminder text in IT" -- every weekly digest, not only the
    empty ones."""
    real_today = _artist_digest_setup(world)
    soon = (real_today + timedelta(days=9)).strftime("%Y-%m-%d")
    _night(world, 6410, soon, booked_artist=61)
    world.commit()
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert built["ok"] and not built.get("quiet"), built.get("reason")
    assert "Recommend GigsFill" in built["body"]
    assert ogd.RECOMMEND_BLOCK_HTML in built["body"], (
        "the block was re-typed rather than shared")


def test_the_two_recommend_wordings_say_the_same_thing(world):
    """One is a template (admin-editable), one is a constant inside a
    hand-built body. Two wordings for one feature drift, so the pair is
    pinned on the facts that matter: the button's name, where it is, and
    that it is a VENUE being recommended."""
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES["artist_weekly_nothing_new"]["body"]
    const = ogd.RECOMMEND_BLOCK_HTML
    for phrase in ("Recommend GigsFill",
                   "under your name in the top right",
                   "Know a venue that should be on GigsFill?"):
        assert phrase in tpl, f"template is missing {phrase!r}"
        assert phrase in const, f"the constant is missing {phrase!r}"


def test_the_artist_digest_carries_an_unsubscribe_header(world, monkeypatch):
    """`send_email`'s own docstring: any bulk notification MUST pass one.
    Gmail and Yahoo have required a working one-click unsubscribe from bulk
    senders since Feb 2024, and the penalty lands on the domain that also
    carries contracts and payout notices. This sender had never passed it,
    which matters more now that it reaches artists with nothing matching
    them -- the likeliest people to mark it spam."""
    real_today = _artist_digest_setup(world)
    soon = (real_today + timedelta(days=9)).strftime("%Y-%m-%d")
    _night(world, 6411, soon, booked_artist=61)
    world.commit()
    sent = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k:
                            (sent.append((to, k)) or True))
    real_dt = ogd.datetime
    inst = (datetime.combine(real_today, datetime.min.time(),
                             tzinfo=timezone.utc) + timedelta(hours=15))

    class _Clock(real_dt):
        @classmethod
        def now(cls, tz=None):
            return inst.astimezone(tz) if tz else inst.replace(tzinfo=None)

    ogd.datetime = _Clock
    try:
        assert ogd.send_daily_artist_digest(_raw(world), {"username": "x"}) == 1
    finally:
        ogd.datetime = real_dt
    to, kw = sent[0]
    assert kw["unsub_user_id"] == 63, kw
    assert kw["unsub_type"] == "open_gig_daily_digest", kw


def test_the_quiet_email_is_logged_under_its_own_template_key(world,
                                                              monkeypatch):
    """Otherwise the admin Email Log cannot tell a real digest from a
    nothing-happened one, and "how many artists heard nothing this week" is
    exactly the number worth watching."""
    real_today = _artist_digest_setup(world)
    sent = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k:
                            (sent.append(k.get("template_key")) or True))
    real_dt = ogd.datetime
    inst = (datetime.combine(real_today, datetime.min.time(),
                             tzinfo=timezone.utc) + timedelta(hours=15))

    class _Clock(real_dt):
        @classmethod
        def now(cls, tz=None):
            return inst.astimezone(tz) if tz else inst.replace(tzinfo=None)

    ogd.datetime = _Clock
    try:
        ogd.send_daily_artist_digest(_raw(world), {"username": "x"})
    finally:
        ogd.datetime = real_dt
    assert sent == ["artist_weekly_nothing_new"], sent


def test_no_user_facing_copy_still_calls_the_digest_daily(world):
    """The weekly email points the artist at their notification
    preferences, where the toggle used to read "Daily Open-Gig Digest" and
    "one consolidated email per day". A sentence is not a code path and
    nothing fails when it lies -- the literal "24 hours" survived four
    places for two days after the offer window became venue-chosen.

    The preference KEY stays `open_gig_daily_digest` on purpose: it is
    written into every existing `email_preferences` row, and renaming it
    would silently re-enable the digest for everyone who had switched it
    off. So this reads the VISIBLE strings and ignores the key.
    """
    import re
    from tests.conftest import code_only
    import pathlib as _pl
    root = _pl.Path(__file__).resolve().parents[1]

    js = (root / "app/static/js/user-profile.js").read_text()
    # Strip JS line comments, which legitimately quote the old label while
    # explaining why the key keeps it.
    js_code = "\n".join(l for l in js.splitlines()
                        if not l.strip().startswith("//"))
    for bad in ("Daily Open-Gig Digest", "daily digest", "daily summary",
                "email per day"):
        assert bad not in js_code, (
            f"the preferences UI still says {bad!r}, which the weekly "
            f"email now contradicts")

    html = (root / "app/user-profile.html").read_text()
    assert "Daily Digest" not in html and "daily open-gig digest" not in html

    tpl = code_only((root / "backend/email_templates.py").read_text())
    assert "daily digest" not in tpl.lower(), (
        "a template still promises a daily digest")

    # And the key itself is untouched, which is the other half of the rule.
    assert "'open_gig_daily_digest'" in js, "the preference key was renamed"


def test_the_sender_only_allows_an_empty_one_on_the_weekly_beat(world,
                                                                monkeypatch):
    """The mutation that survived the first draft.

    `test_a_quiet_artist_week_is_still_silent_on_the_daily_beat` pins
    `build_digest_for_user`'s default, which says nothing about whether the
    SENDER passes `allow_empty` conditionally -- so hard-coding it to True
    passed every other test here. Flip the platform setting to `daily` and
    the quiet email must not go out at all, or reverting to daily would
    mail every artist an empty page every morning.
    """
    real_today = _artist_digest_setup(world)        # no gigs for this act
    # INSERT, not UPDATE: `_artist_digest_setup` does not create this row,
    # so an UPDATE matches nothing and the test passes against the weekly
    # beat it is meant to be contrasting with.
    world.execute(text("""INSERT INTO platform_settings
            (setting_key, setting_value)
            VALUES ('open_gig_digest_frequency', 'daily')"""))
    # On the daily beat the gate is `== hour`, so the clock has to land on
    # it exactly; the hour is set from the patched instant rather than
    # guessed, because the artist is in Pacific and the offset moves with
    # DST.
    from zoneinfo import ZoneInfo
    inst = (datetime.combine(real_today, datetime.min.time(),
                             tzinfo=timezone.utc) + timedelta(hours=15))
    local_hour = inst.astimezone(ZoneInfo("America/Los_Angeles")).hour
    world.execute(text("""UPDATE platform_settings SET setting_value = :h
             WHERE setting_key = 'open_gig_daily_digest_hour'"""),
        {"h": str(local_hour)})
    world.commit()
    assert ogd._digest_weekday(_raw(world)) is None, "still on the weekly beat"

    sent = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k: (sent.append(to)
                                                          or True))
    real_dt = ogd.datetime

    class _Clock(real_dt):
        @classmethod
        def now(cls, tz=None):
            return inst.astimezone(tz) if tz else inst.replace(tzinfo=None)

    ogd.datetime = _Clock
    try:
        # The user IS due (the hour matches), so nothing else is holding
        # this back -- which is what makes the assertion mean something.
        assert 63 in ogd._due_users_live(_raw(world), local_hour, None)
        assert ogd.send_daily_artist_digest(_raw(world), {"username": "x"}) == 0
    finally:
        ogd.datetime = real_dt
    assert sent == [], (
        "a quiet artist was mailed on the DAILY beat -- reverting to daily "
        "would send an empty page every morning: %r" % sent)


# ── the artist can still switch it off, including the empty one ──────────

def test_switching_the_preference_off_stops_the_quiet_email_too(world,
                                                                monkeypatch):
    """The owner, after the quiet-week email went in: *"does artist still
    have preference in settings to turn off update emails? they should if
    not."*

    They do, and the gate sits BEFORE `build_digest_for_user`, so it
    catches the new empty version as well as a populated one. That ordering
    is the whole of it: a preference checked after the body is built would
    read as working on every populated digest and leak the quiet one, which
    is the email an artist who is not using GigsFill is most likely to want
    stopped.
    """
    real_today = _artist_digest_setup(world)        # nothing booked
    world.execute(text("""INSERT INTO email_preferences
            (user_id, notification_type, enabled)
            VALUES (63, 'open_gig_daily_digest', 0)"""))
    world.commit()
    sent = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k: (sent.append(to)
                                                          or True))
    real_dt = ogd.datetime
    inst = (datetime.combine(real_today, datetime.min.time(),
                             tzinfo=timezone.utc) + timedelta(hours=15))

    class _Clock(real_dt):
        @classmethod
        def now(cls, tz=None):
            return inst.astimezone(tz) if tz else inst.replace(tzinfo=None)

    ogd.datetime = _Clock
    try:
        assert 63 in ogd._due_users_live(_raw(world), 6,
                                         ogd._digest_weekday(_raw(world))), (
            "the user is not even due, so this would pass for the wrong "
            "reason")
        assert ogd.send_daily_artist_digest(_raw(world), {"username": "x"}) == 0
    finally:
        ogd.datetime = real_dt
    assert sent == [], "an opted-out artist was mailed anyway: %r" % sent


def test_switching_it_off_stops_a_populated_digest_as_well(world, monkeypatch):
    real_today = _artist_digest_setup(world)
    soon = (real_today + timedelta(days=9)).strftime("%Y-%m-%d")
    _night(world, 6420, soon, booked_artist=61)
    world.execute(text("""INSERT INTO email_preferences
            (user_id, notification_type, enabled)
            VALUES (63, 'open_gig_daily_digest', 0)"""))
    world.commit()
    sent = []
    monkeypatch.setattr(sched, "send_email",
                        lambda cfg, to, subj, body, **k: (sent.append(to)
                                                          or True))
    real_dt = ogd.datetime
    inst = (datetime.combine(real_today, datetime.min.time(),
                             tzinfo=timezone.utc) + timedelta(hours=15))

    class _Clock(real_dt):
        @classmethod
        def now(cls, tz=None):
            return inst.astimezone(tz) if tz else inst.replace(tzinfo=None)

    ogd.datetime = _Clock
    try:
        assert ogd.send_daily_artist_digest(_raw(world), {"username": "x"}) == 0
    finally:
        ogd.datetime = real_dt
    assert sent == []


def test_no_row_means_the_update_is_ON(world):
    """The default has to be ON for a digest -- but it is answered in two
    places with two different rules, so they are checked against each
    other. `email_service.user_has_email_enabled` defaults a type OFF when
    it is in `BLAST_OFF_DEFAULTS`, while this sender's own raw check
    defaults ON; if the digest were ever added to that frozenset the two
    would disagree and the sender would win, mailing people the preferences
    page says are opted out."""
    from backend.email_service import BLAST_OFF_DEFAULTS
    assert "open_gig_daily_digest" not in BLAST_OFF_DEFAULTS, (
        "the digest is default-OFF to email_service and default-ON to its "
        "own sender -- the two have to agree")


def test_the_toggle_is_actually_rendered_in_the_preferences_page(world):
    """A preference nothing draws is not a preference. The master row is
    built from `blastLabels` / `blastDefaults`, and the email now sends the
    artist to this page by name."""
    import pathlib as _pl
    js = (_pl.Path(__file__).resolve().parents[1]
          / "app/static/js/user-profile.js").read_text()
    assert "var DIGEST_KEY = 'open_gig_daily_digest';" in js
    assert "buildRow(DIGEST_KEY, blastLabels[DIGEST_KEY]" in js, (
        "the master toggle row is no longer drawn")
    assert "'open_gig_daily_digest': { title: 'Weekly Gig Update'" in js
    assert "'open_gig_daily_digest': true," in js, (
        "the UI default no longer matches the sender's")


def test_the_unsubscribe_header_type_is_the_one_the_sender_honors(world):
    """The one-click endpoint flips `email_preferences` for whatever type
    the TOKEN carries, so the type in the header has to be the same string
    the sender gates on -- otherwise the recipient unsubscribes from
    something nobody sends and keeps getting this."""
    import pathlib as _pl
    src = (_pl.Path(__file__).resolve().parents[1]
           / "backend/services/open_gig_digest.py").read_text()
    i = src.index("def send_daily_artist_digest")
    fn = src[i:]
    assert 'unsub_type="open_gig_daily_digest"' in fn
    assert "notification_type = 'open_gig_daily_digest'" in fn, (
        "the sender's own gate reads a different type than it advertises")


# ── several acts under one account ───────────────────────────────────────

def test_the_quiet_email_names_every_act_on_the_account(world):
    """2026-12-01, the owner: *"i only received the artist email for fridays
    past. i wo think id get it for other bands too but didnt...and, maybe
    with multiple artists under same user, we combine."*

    Combining is already what the POPULATED digest does -- one email per
    user with every act's gigs merged in -- but the quiet path named
    `artists[0]`, which under `ORDER BY a.id` means the LOWEST ID. So a
    user with three bands got an email about one of them, picked
    arbitrarily, that silently ignored the rest. The same
    `_artist_for_user` trap, in a new place. User 3 really received *"No new
    gigs near Stage 5 Clinger this week"* with two more acts on the
    account.
    """
    _artist_digest_setup(world)
    world.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                               artist_type)
            VALUES (62, 63, 'Second Act', 'Ventura', 'CA', 'Live Band'),
                   (64, 63, 'Third Act', 'Ventura', 'CA', 'DJ')"""))
    world.commit()
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert built["ok"] and built.get("quiet")
    for name in ("The Act", "Second Act", "Third Act"):
        assert name in built["body"], f"{name} is missing from the body"
    assert "every act on your account" in built["body"]


def test_the_subject_caps_the_names_so_it_does_not_truncate(world):
    """Three band names run past where every mail client cuts a subject."""
    _artist_digest_setup(world)
    world.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                               artist_type)
            VALUES (62, 63, 'Second Act', 'Ventura', 'CA', 'Live Band'),
                   (64, 63, 'Third Act', 'Ventura', 'CA', 'DJ')"""))
    world.commit()
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert "1 more" in built["subject"], built["subject"]
    assert "Third Act" not in built["subject"], built["subject"]
    assert len(built["subject"]) < 80, built["subject"]


def test_one_act_reads_naturally_in_both(world):
    _artist_digest_setup(world)
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert built["subject"] == "No new gigs near The Act this week", built["subject"]
    assert "+" not in built["subject"]


def test_the_two_salutations_come_from_one_helper(world):
    """The populated digest and the quiet one must not drift into naming a
    different number of acts for the same account."""
    import inspect
    src = inspect.getsource(ogd.build_digest_for_user)
    assert "join_act_names" in src
    assert "artists[0][1]" not in src, (
        "the lowest-id act is being named again")


def test_the_name_joiner_handles_the_empty_and_single_cases(world):
    j = ogd.join_act_names
    assert j([]) == "there"
    assert j([None, "  "]) == "there"
    assert j(["Solo Act"]) == "Solo Act"
    assert j(["A", "B"]) == "A + B"
    assert j(["A", "B", "C"], limit=2) == "A + B + 1 more"
    assert j(["A", "B", "C", "D"], limit=2) == "A + B + 2 more"


def test_a_populated_digest_names_every_contributing_act(world):
    """The behavioral half of the shared joiner, and the one a source check
    cannot make: a source check passes as long as the helper is called
    SOMEWHERE in the function, which it still is from the quiet path.

    Two acts on one account, both with a booked night, one email -- so both
    names have to appear. The owner's *"maybe with multiple artists under
    same user, we combine"* is already true of the populated digest, and
    this is what stops it quietly regressing to one name.
    """
    real_today = _artist_digest_setup(world)
    world.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                               artist_type, latitude, longitude)
            VALUES (62, 63, 'Second Act', 'Ventura', 'CA', 'Live Band',
                    34.27, -119.22)"""))
    world.commit()
    d1 = (real_today + timedelta(days=8)).strftime("%Y-%m-%d")
    d2 = (real_today + timedelta(days=9)).strftime("%Y-%m-%d")
    _night(world, 6430, d1, booked_artist=61)
    _night(world, 6431, d2, booked_artist=62)
    world.commit()

    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert built["ok"] and not built.get("quiet"), built.get("reason")
    assert built["counts"]["booked"] == 2, built["counts"]

    # The SALUTATION specifically, not just "somewhere in the body": the gig
    # rows name each act anyway for a multi-act user, so a body-wide search
    # passes with a salutation naming one of them. That is how the first
    # draft of this test let the mutation through.
    body = built["body"]
    intro = body[body.index("here's your next 4 weeks") - 200:
                 body.index("here's your next 4 weeks")]
    for name in ("The Act", "Second Act"):
        assert name in intro, (
            f"{name} contributed a booked night and the salutation does not "
            f"name it: {intro.strip()!r}")


def test_the_admin_banner_clears_the_tab_bar(world):
    """2026-12-01, the owner: *"admin page has an alert at top but its cut
    off, cant read top of it"*.

    The admin page's top WAS a stack of three out-of-flow bars:
    `.app-header` sticky at top:0 (61px rendered, in flow), `.tabs` FIXED
    at top:60 height:50 z-index:90 opaque, and `.ps-subtabs` fixed at
    top:110 height:38 (border included -- `* { box-sizing: border-box }`
    is global) z-index 85 opaque, on Platform Settings, the DEFAULT tab.
    So the painted-over band ran 60-148, the container started at 61, and
    66px of clearance put the banner's top at 127: twenty-one pixels
    inside it. `.tab-content:has(.ps-subtabs)` reserved 48px for that bar,
    but the alert banner is not inside a `.tab-content` -- it sits above
    `.tabs` -- so it got no sub-tab clearance at all. The 2026-11-23 note
    predicted this in words: *"gone entirely on a tab that also has a
    sub-tab row"*.

    The fix then was to raise this page's own padding 66 -> 104, which
    cleared the bar at the cost of 38px of dead space on the five tabs
    with no sub-tabs. Later the same day the owner's in-flow sub-tab
    design was swept across all four bars (*"yes do the sweep on
    others"*), so **the third bar no longer exists** and the workaround
    went with it: the padding is back to the shared 66px and the `:has()`
    override is gone.

    THIS TEST THEREFORE CHANGED SHAPE, deliberately. It used to assert a
    `>= 88` floor, which is the leftover of a bug once its cause is gone
    -- the same trap `test_review_gate.py` fell into when it pinned the
    literal `date('now')` and broke the day that bug was fixed. What it
    pins now is the cause: `.tabs` is the only out-of-flow bar left above
    the container, so the floor is its bottom edge (110) minus the
    container's start (61), and NO sub-tab bar may be fixed again.

    This reads the stylesheet, which proves nothing about RENDERING --
    there is no browser here and jsdom has no layout engine. The
    behavioral half (document order, and the overflow ancestry that
    decides whether `sticky` works at all) is
    `tests/js/every_subtab_row_is_in_flow.js`.
    """
    import pathlib as _pl
    import re
    root = _pl.Path(__file__).resolve().parents[1]
    html = (root / "app/admin.html").read_text()
    # CSS comments stripped FIRST. The rule's own comment explains the fix
    # and quotes `{ padding-top: 66px }`, whose closing brace ends a
    # non-greedy match before the real declaration -- which is how the first
    # draft of this test failed against correct code. The same
    # comments-are-not-code trap as `code_only`, one language over.
    html = re.sub(r"/\*.*?\*/", "", html, flags=re.S)
    css = (root / "app/static/css/gigsfill.css").read_text()
    css_code = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    m = re.search(r"\.admin-container\s*\{(.*?)\}", html, re.S)
    assert m, "the .admin-container rule is gone"
    block = m.group(1)
    pad = re.search(r"padding:\s*(\d+)px", block)
    assert pad, f"no padding shorthand on .admin-container: {block!r}"
    top = int(pad.group(1))
    #  header 61  +  padding  >=  the bottom of .tabs (110), the only
    #  out-of-flow bar left above the container.
    assert top >= 49, (
        f".admin-container's own padding-top is {top}px. `.tabs` is fixed "
        f"and ends at 110 while the container starts at 61, so anything "
        f"under 49px puts the alert banner behind the tab bar. This is the "
        f"page's own value, which is what a browser without `:has()` "
        f"support falls back to.")

    # No sub-tab bar may rejoin the fixed stack: that is what painted over
    # the banner, and it is the one regression this page cannot see coming
    # (the five tabs without sub-tabs would still look perfect).
    refixed = re.search(
        r"\.(?:ec|legal|ps|artist-legal)-subtabs[^{}]*\{[^}]*position:\s*fixed",
        css_code)
    assert not refixed, (
        "a sub-tab bar is fixed again, which is what cut this banner off: "
        + refixed.group(0)[:120])

    # And the 48px reservation that only an out-of-flow bar needs.
    assert ".tab-content:has(.ps-subtabs)" not in css_code, (
        "the 48px reservation is back; with the bar in flow that is a "
        "48px hole above the Platform Settings content")

    # The page no longer restates the shared clearance. Two copies of one
    # number is how 104 outlived the bar it was clearing.
    assert ".admin-container:has(> .tabs)" in css, \
        "the shared clearance rule is gone"
    override = re.search(
        r"\.admin-container:has\(>\s*\.tabs\)\s*\{[^}]*padding-top:\s*(\d+)px",
        html)
    assert not override, (
        f"admin.html overrides the shared :has() rule again with "
        f"{override.group(1) if override else ''}px; the shared 66px and "
        f"the page's own padding already agree")

    # And the geometry the floor comes from, so a bar changing height
    # fails here rather than in somebody's browser.
    rule = re.search(r"\.tabs\s*\{(.*?)\}", css, re.S)
    assert rule, ".tabs"
    assert "top: 60px" in rule.group(1), (
        ".tabs no longer sits at 60px; the 49px floor above was derived "
        "from it")
    assert "height: 50px" in rule.group(1), (
        ".tabs is no longer 50px tall; recompute the floor")

def test_the_toggle_renders_in_a_real_dom():
    """`tests/js/the_weekly_update_toggle_is_findable.js` drives the real
    user-profile page and the real script.

    Everything above this is source text, and source text is what let the
    first answer to *"i dont see the setting for weekly update in artist
    page"* be "it renders, I checked" -- a grep for `buildRow(DIGEST_KEY,
    ...)` that proved nothing about the page. This one asserts the row is in
    the DOM, named, wired to the type the sender gates on, defaulting ON
    with no stored preference, OFF with one, and under a heading that
    mentions it.
    """
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", "tests/js/the_weekly_update_toggle_is_findable.js"],
        capture_output=True, text=True, timeout=120,
        cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]))
    assert res.returncode == 0, res.stdout + res.stderr


def test_the_artist_page_points_at_the_account_wide_settings():
    """2026-12-01, the owner: *"user profile page has settings/notifications
    tab...artists do not. should we put it under profile instead of adding
    notifications for artists separately, since only one?"*

    Under profile, and the schema decides it: `email_preferences` and
    `sms_preferences` are keyed on `user_id` ALONE -- no `artist_id`, and no
    notification columns on `artists`. These settings are per ACCOUNT, so a
    copy of them on the artist page would imply per-act control that does
    not exist: switching the weekly update off on one act's page would
    switch it off for every other act the same person owns. That is a UI
    that lies, which is worse than one that is hard to find. It would also
    contradict the weekly email, which says it covers every act on the
    account in one message.

    What the page needed was a POINTER, which it had none of -- the owner
    looked for the switch here twice.
    """
    import pathlib as _pl
    root = _pl.Path(__file__).resolve().parents[1]
    html = (root / "app/artist-edit.html").read_text()
    assert "user-profile.html?tab=email" in html, (
        "the artist page still says nothing about notifications")
    assert "not per act" in html, (
        "it should say WHY the setting is not here, or the next person "
        "adds a per-act copy of it")

    # And no per-act preference UI crept in alongside the pointer.
    for leak in ("toggleEmailPreference", "user-email-preferences",
                 "notification_type"):
        assert leak not in html, (
            f"artist-edit.html has started writing preferences itself "
            f"({leak}) -- they are keyed on user_id, so this page cannot "
            f"scope them to one act")


def test_a_stored_opt_out_is_reported_back_to_the_page(world):
    """2026-12-01. The setting worked and the page lied about it.

    `GET /api/user-email-preferences` builds its type list from
    `email_templates.template_key` filtered to `artist_`/`venue_` prefixes,
    plus a hardcoded blast list. `open_gig_daily_digest` matches none of
    that -- it is not a template key at all -- so the endpoint never
    reported it and the profile toggle fell back to its default (ON) on
    every load. An artist who switched the weekly update off saw it on
    again the next time they looked.

    The SENDER honored the stored row throughout, which is what makes this
    the worse half of the bug: the preference was being respected and the
    person had no way to tell. Two real artists were in exactly that state
    when it was found, having unsubscribed within half a minute of the
    accidental send.
    """
    from backend.routes import emails as _em

    class _U:
        id = 63
        is_admin = "false"

    world.execute(text("""INSERT INTO email_preferences
            (user_id, notification_type, enabled)
            VALUES (63, 'open_gig_daily_digest', 0)"""))
    world.commit()
    prefs = _em.get_user_email_preferences(user=_U(), db=world)
    by_type = {p["notification_type"]: p["enabled"] for p in prefs}
    assert "open_gig_daily_digest" in by_type, (
        "the endpoint still does not report the weekly update, so the "
        "toggle shows its default whatever the artist chose")
    assert by_type["open_gig_daily_digest"] == 0, by_type["open_gig_daily_digest"]


def test_with_no_row_the_endpoint_reports_it_ON(world):
    """And the default it reports has to match the sender's own, which also
    defaults ON -- otherwise the page says opted-out while mail goes."""
    from backend.routes import emails as _em

    class _U:
        id = 63
        is_admin = "false"

    prefs = _em.get_user_email_preferences(user=_U(), db=world)
    by_type = {p["notification_type"]: p["enabled"] for p in prefs}
    assert by_type.get("open_gig_daily_digest") is True, by_type.get(
        "open_gig_daily_digest")


def test_every_toggle_the_page_draws_is_reported_by_the_api(world):
    """The rule, not the instance. A toggle the API never reports renders
    its default for ever, so a stored choice is invisible -- and nothing
    about that looks broken from either side."""
    import re
    import pathlib as _pl
    from backend.routes import emails as _em

    class _U:
        id = 63
        is_admin = "false"

    # Templates have to exist for the endpoint's own type list to be real.
    from backend.email_templates import TEMPLATES
    for key in list(TEMPLATES)[:400]:
        world.execute(text("""INSERT OR IGNORE INTO email_templates
                (template_key, subject, body) VALUES (:k, 's', 'b')"""),
            {"k": key})
    world.commit()

    reported = {p["notification_type"]
                for p in _em.get_user_email_preferences(user=_U(), db=world)}
    js = (_pl.Path(__file__).resolve().parents[1]
          / "app/static/js/user-profile.js").read_text()
    drawn = set()
    for start, end in (("const artistLabels", "const blastLabels"),
                       ("const blastLabels", "const blastDefaults")):
        block = js[js.index(start):js.index(end)]
        drawn |= set(re.findall(r"'([a-z0-9_]+)':\s*\{", block))
    missing = sorted(drawn - reported)
    assert not missing, (
        f"the profile page draws toggles the API never reports, so a stored "
        f"choice on them is invisible: {missing}")


def test_the_quiet_email_leads_with_the_ask_not_the_profile(world):
    """2026-12-01, second pass. The first draft opened with *"it is worth a
    look at your profile: your artist type, the styles you play..."* --
    correct advice when a badly-filled profile is the problem, and the wrong
    advice here. The owner, asked why no real artist had anything to send:
    *"im still testing, trying to get real venues on board!!"*

    With one real venue on the platform, that paragraph sent artists to
    adjust settings that could not help and implied the gap was theirs. The
    ask is the only part that can change anything, so it leads; the profile
    hint survives lower down, where it is true without being the lede.
    """
    _artist_digest_setup(world)
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    body = built["body"]

    ask = body.lower().find("recommend")
    profile = body.lower().find("styles you play")
    assert ask > -1, "the recommend ask is gone"
    if profile > -1:
        assert ask < profile, (
            "the profile advice comes before the ask again")

    # And the headline is the ask, not the absence.
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES["artist_weekly_nothing_new"]["body"]
    h1 = tpl[tpl.index("<h1"):tpl.index("</h1>")]
    assert "venue" in h1.lower(), f"the headline is not the ask: {h1!r}"

    # The honest reason is stated rather than implied.
    assert "still signing venues up" in body, (
        "it no longer says why the week is quiet, which is the thing that "
        "stops the artist blaming their own profile")


def test_the_template_hint_matches_what_the_body_declares(world):
    """A `TEMPLATE_VARS` hint naming a variable the sender does not supply
    tells admin to use something that mails as a literal `{{tag}}`; one
    MISSING from the hint hides a real variable from whoever edits the
    copy. The new `recommend_url` is the live example."""
    import re
    import pathlib as _pl
    from backend.email_templates import TEMPLATES
    root = _pl.Path(__file__).resolve().parents[1]
    # REPOINTED 2026-12-16: the hand-written TEMPLATE_VARS map this read
    # is gone -- 25 of its 61 entries named a variable the body does not
    # have -- and the admin guide is DERIVED from the body, so
    # hint == body now holds for all 90 templates by construction. See
    # tests/test_the_admin_hint_is_the_body.py.
    t = TEMPLATES["artist_weekly_nothing_new"]
    declared = set(re.findall(r"\{\{[#/]?(\w+)\}\}", t["body"] + t["subject"]))
    assert "recommend_url" in declared, (
        "the quiet-week body no longer names recommend_url, so the derived "
        "admin guide will not offer it either -- this test's live example")

    # And the sender supplies every one of them.
    _artist_digest_setup(world)
    built = ogd.build_digest_for_user(_raw(world), 63, allow_empty=True)
    assert "{{" not in built["body"], (
        "an unsubstituted variable reached the body")
    assert "{{" not in built["subject"], built["subject"]


def test_the_copy_never_names_a_setting_that_does_not_exist(world):
    """2026-12-01, the owner, reading the preview: *"you have a line in
    there that says the lineups you can bring and how far you will travel
    ...We don't have a setting where they can say how far they will
    travel."*

    He was right. There is no travel/radius/distance column on `artists`,
    no field for one on `artist-edit.html` (every "radius" there is CSS
    `border-radius`), and the digest's nearby search uses a FIXED
    `_NEARBY_RADIUS_MI = 20` measured from the act's own town. The email was
    telling artists to adjust a control that is not there -- the same
    failure as a button the server refuses, and worse in an email, because
    they go looking and find nothing.

    So: every profile field this email tells an artist to check must be a
    real, editable column on `artists`.
    """
    import re
    from backend.email_templates import TEMPLATES

    body = TEMPLATES["artist_weekly_nothing_new"]["body"]
    cols = {r[1] for r in world.execute(text(
        "SELECT * FROM artists LIMIT 0")).cursor.description and []} or set()
    # `PRAGMA` through the session, which works on the fixture's SQLite.
    cols = {row[1] for row in world.execute(
        text("SELECT * FROM pragma_table_info('artists')")).fetchall()}

    # Phrases that promise a control, mapped to the column that backs them.
    # The check is INVERTED on purpose: the sentence is parsed and every
    # item in it must appear here, so a newly invented field fails instead
    # of passing unseen. An allowlist that only validates phrases it already
    # knows about is no guard at all -- the first draft of this let "your
    # preferred night of the week" through without a murmur.
    PROMISES = {
        "your artist type": "artist_type",
        "the styles you play": "styles",
        "the line-ups you can bring": "band_formats",
        "the town you are based in": "city",
        "your repertoire": "repertoire",
    }
    clause = re.search(r"reach you at all &mdash;(.*?)\.", body, re.S)
    assert clause, "the profile sentence has changed shape; update this test"
    items = [x.strip().rstrip(".") for x in
             re.split(r",| and ", re.sub(r"<[^>]+>", "", clause.group(1)))
             if x.strip()]
    assert items, "the sentence names nothing"
    for item in items:
        assert item in PROMISES, (
            f"the email tells an artist to check {item!r}, which this test "
            f"does not know to be a real setting. If it is one, add it to "
            f"PROMISES with its column; if it is not, the email is sending "
            f"them to look for something that does not exist.")
        assert PROMISES[item] in cols, (
            f"the email says {item!r} but `artists` has no "
            f"{PROMISES[item]!r} column, so there is nothing to change")

    # And the specific claim that was wrong stays gone.
    #
    # 2026-12-03 added `artists.calendar_radius_miles`, which tripped this
    # check -- correctly, since it rested on "no such column exists". The
    # answer is NOT to delete the guard but to say why that column still
    # does not redeem the sentence.
    #
    # Later the same day the digest's NEARBY block was wired to it, so
    # the box is no longer inert here: widen it and that one section
    # reaches further (the comment that used to sit in this spot said the
    # search was still a fixed 20 -- it is not, and a stale reason is
    # worse than none, because the next reader checks the reason rather
    # than the claim). What has not changed is the SCOPE. The nearby
    # block is the one section an act's own radius moves: the main open
    # list is preferred status and the venue's own filters, and all three
    # blasts measure from the VENUE's `radius_miles` outwards -- a venue
    # decides how far it will reach for an act, and no artist setting
    # overrides that. So "set how far you will travel and more gigs will
    # reach you" is still a promise this product does not keep, and the
    # copy still must not make it.
    #
    # Any OTHER travel-ish column is still a reason to revisit the copy.
    VIEW_ONLY = {"calendar_radius_miles"}
    travelish = [c for c in cols
                 if any(k in c.lower()
                        for k in ("radius", "travel", "distance", "miles"))
                 and c.lower() not in VIEW_ONLY]
    assert not travelish, (
        f"`artists` has gained {travelish}; the email may now honestly "
        f"mention how far an act will travel")
    for banned in ("how far you will travel", "how far you travel",
                   "travel radius", "distance you will travel",
                   "how far you are willing to travel"):
        assert banned not in body.lower(), (
            f"the email promises a travel setting again ({banned!r}). "
            f"`calendar_radius_miles` is not one: it sets how far the "
            f"act's OWN calendar and this digest's nearby block look, "
            f"and changes nothing about who can reach them -- every "
            f"blast measures from the venue's radius outwards -- so "
            f"pointing them at it would not make the sentence true")


# ── the venue's quiet week, which is NOT silent either now ──────────────

def test_a_venue_with_an_empty_calendar_still_hears_from_us(world, mail):
    """2026-12-01, the owner: *"venue user should also get a weekly update
    email even if nothing happening...again, keep gigsfill in front of
    them"* -- the artist side's rule applied here.

    A venue reaches this state only with NOTHING in the window: no
    bookings, no drafts, no open nights, no picks. That is a venue nothing
    can happen for, which is exactly when hearing from us is worth
    something.
    """
    assert _send_only(world, VENUE) == 1, (
        "a venue with an empty calendar got nothing")
    assert len(mail) == 2, [m[0] for m in mail]
    subject, body = mail[0][1], mail[0][2]
    assert "Nothing on the calendar" in subject, subject
    assert "nothing reaches an artist until a date is up" in body.lower()
    assert mail[0][3]["template_key"] == vd.EMPTY_TEMPLATE_KEY, (
        "logged as a normal update, so 'how many venues had an empty "
        "calendar' is unanswerable from the Email Log")


def test_the_empty_email_says_what_happens_once_a_date_is_up(world, mail):
    """And it differs by mode. MODE_NOTE answers what becomes of a night
    that EXISTS with nobody on it, which reads oddly when there is no night
    at all -- so the empty case has its own pair."""
    _send(world)
    body = mail[0][2]
    assert "book it themselves" in body, body[:200]

    mail.clear()
    # The hand-booking venue's calendar is empty too.
    world.execute(text("UPDATE venue_digest_log SET week = 'x' "
                       "WHERE venue_id = :v"), {"v": HAND})
    world.commit()
    built = vd.build(_raw(world), HAND, _d(0))
    assert built["ok"] and built.get("empty")
    note = built["variables"]["mode_note"]
    assert "You pick who plays" in note, note
    assert "books first" in note, (
        "the hand-booking venue is not told its dates are not published to "
        "whoever books first -- the expensive instinct")


def test_a_hidden_venue_with_an_empty_calendar_is_told_it_is_hidden(world):
    """Two true things, and being hidden is the one that matters: adding
    dates to a hidden venue changes nothing."""
    world.execute(text("UPDATE venues SET is_live = 0 WHERE id = :v"),
                  {"v": VENUE})
    world.commit()
    built = vd.build(_raw(world), VENUE, PT_TODAY)
    assert built["ok"] and built.get("empty")
    assert "HIDDEN" in built["variables"]["mode_note"]


def test_a_venue_with_something_to_report_gets_the_normal_email(world, mail):
    """The empty path must not swallow the real one."""
    _night(world, 6160, _d(5), booked_artist=61)
    _send(world)
    assert mail[0][3]["template_key"] == vd.TEMPLATE_KEY
    assert "The next 30 days" in mail[0][1], mail[0][1]


def test_allow_empty_false_still_reports_nothing_to_say(world):
    """The preview and admin paths ask "is there anything to report"
    without rendering an email."""
    built = vd.build(_raw(world), VENUE, PT_TODAY, allow_empty=False)
    assert built["ok"] is False
    assert built["reason"] == "nothing to say"


def test_the_venue_update_has_an_opt_out_the_api_reports(world):
    """It shipped with no toggle anywhere and no entry in the settings API
    -- the fourth instance this week of a verified backend and an assumed
    control. An email that arrives every Monday whether or not anything
    happened is the last one that should be unavoidable."""
    import re
    import pathlib as _pl
    from backend.routes import emails as _em

    class _U:
        id = 61
        is_admin = "false"

    reported = {p["notification_type"]
                for p in _em.get_user_email_preferences(user=_U(), db=world)}
    assert vd.NOTIFICATION_TYPE in reported, (
        f"{vd.NOTIFICATION_TYPE} is not reported by the settings API, so a "
        f"venue's choice cannot be shown back to them")

    js = (_pl.Path(__file__).resolve().parents[1]
          / "app/static/js/user-profile.js").read_text()
    # venueLabels is the LAST of the three blocks, so slice forward from it
    # rather than to blastLabels, which sits above it.
    start = js.index("const venueLabels")
    block = js[start:js.index("\n    };", start)]
    assert f"'{vd.NOTIFICATION_TYPE}'" in block, (
        "the venue preferences section draws no row for the weekly update")
    assert "Weekly Venue Update" in block


def test_the_empty_template_hint_matches_its_body(world):
    import re
    import pathlib as _pl
    from backend.email_templates import TEMPLATES
    root = _pl.Path(__file__).resolve().parents[1]
    # REPOINTED 2026-12-16: the hand-written TEMPLATE_VARS map this read
    # is gone -- 25 of its 61 entries named a variable the body does not
    # have -- and the admin guide is DERIVED from the body, so
    # hint == body now holds for all 90 templates by construction. See
    # tests/test_the_admin_hint_is_the_body.py.
    t = TEMPLATES[vd.EMPTY_TEMPLATE_KEY]
    declared = set(re.findall(r"\{\{[#/]?(\w+)\}\}", t["body"] + t["subject"]))
    assert declared, (
        f"{vd.EMPTY_TEMPLATE_KEY} declares no variables, so the admin "
        f"variables guide is hidden")


# ── a night somebody is waiting on an answer for ─────────────────────────

def _ask_row(db, venue_id, date, artist_name="The Act", artist_id=61,
             reply=None, token="tok-1"):
    create_real_table(db, "showcase_venue_pitches", "artist_showcases")
    db.execute(text("""INSERT INTO artist_showcases
            (id, artist_id, slug, target_date, start_time, end_time, status)
            VALUES (:sid, :a, :slug, :d, '20:00', '23:00', 'open')"""),
        {"sid": abs(hash(token)) % 100000, "a": artist_id,
         "slug": token, "d": date})
    db.execute(text("""INSERT INTO showcase_venue_pitches
            (artist_id, showcase_id, venue_name, venue_email, sent,
             reply_token, reply, claimed_venue_id, body)
            VALUES (:a, :sid, 'x', '', 1, :tok, :r, :v, 'hello')"""),
        {"a": artist_id, "sid": abs(hash(token)) % 100000, "tok": token,
         "r": reply, "v": venue_id})
    db.commit()


def test_an_unanswered_ask_is_in_the_gap_list(world):
    """2026-12-01, found on the dive. The gap list covered every way a
    night can be waiting on the VENUE except this one -- and it is the only
    one with a person waiting at the other end."""
    _ask_row(world, VENUE, _d(12))
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert len(data["showcase_asks"]) == 1
    assert vd.attention_count(data) == 1
    html = vd.render_attention(data)
    assert "asked" in html and "waiting on you" in html, html
    assert "The Act" in html, "the act asking is not named"


def test_the_gap_list_stays_in_date_order_with_the_ask_in_it(world):
    """The first draft of this asserted the ask was listed FIRST, and that
    was wrong about the code and about the reader: `render_attention` sorts
    by date, because a venue is scanning "what is coming up that needs me"
    and one kind of row jumping the order makes that harder to read. The
    ask stands out by its LABEL, which names the act waiting."""
    _ask_row(world, VENUE, _d(20))
    _night(world, 6170, _d(2), draft=1)
    html = vd.render_attention(vd.gather(_raw(world), VENUE, PT_TODAY))
    assert html.index("Not published") < html.index("waiting on you"), (
        "the list is no longer in date order")
    # Both there, and the ask names who is waiting.
    assert "The Act" in html and "waiting on you" in html


def test_a_venue_with_only_an_ask_is_not_told_its_calendar_is_empty(world,
                                                                    mail):
    """The sentence that made this worth finding. The empty-calendar email
    says *"no bookings, no open nights, no drafts"* -- true, and the wrong
    thing to say to a venue an act is waiting on for a named date."""
    _ask_row(world, VENUE, _d(9))
    built = vd.build(_raw(world), VENUE, PT_TODAY)
    assert built["ok"]
    assert not built.get("empty"), (
        "a venue with somebody waiting on it got the nothing-happening "
        "email")
    assert built["counts"]["attention"] == 1


def test_an_answered_ask_is_not_in_the_list(world):
    """`reply = 'yes'` is the OTHER half -- the calendar banner shows that
    one, and it is no longer waiting on an answer. A no is settled."""
    _ask_row(world, VENUE, _d(9), reply="yes", token="tok-yes")
    _ask_row(world, VENUE, _d(10), reply="no", token="tok-no")
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert data["showcase_asks"] == []


def test_another_venues_ask_is_not_in_this_venues_list(world):
    _ask_row(world, HAND, _d(9), token="tok-other")
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert data["showcase_asks"] == []


def test_an_ask_outside_the_window_is_not_in_the_list(world):
    _ask_row(world, VENUE, _d(40), token="tok-far")
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert data["showcase_asks"] == []


def test_a_missing_table_is_no_asks_rather_than_an_error(world):
    """The digest must not lose a venue's whole email over a table that
    arrives with the next schema run."""
    world.execute(text("DROP TABLE IF EXISTS showcase_venue_pitches"))
    world.commit()
    data = vd.gather(_raw(world), VENUE, PT_TODAY)
    assert data["showcase_asks"] == []


# ── a suspended venue is not told to add dates ──────────────────────────
#
# Found on the dive, 2026-12-01. `create_gig`, `update_gig`,
# `new_gig_blast` and `start_hold` all sit behind `block_if_suspended`, so
# a suspended venue cannot do the one thing this email asks of it -- and
# the empty-calendar email asked twice, in a sentence (*"this is the one
# thing worth five minutes"*) and in a green Add-dates button that opens a
# page `venue-payment-guard.js` walls off in non-dismissible `block` mode.
# The gate and the control asking different questions, and here the email
# IS the control.


def _render_nothing_new(variables):
    """The template as the renderer leaves it, so a section that mails as
    literal text is visible to the assertion."""
    from backend.email_templates import TEMPLATES
    from backend.payout_scheduler import _render_vars
    tpl = TEMPLATES["venue_weekly_nothing_new"]
    _subj, body = _render_vars(tpl["subject"], tpl["body"], variables)
    return body


def _suspend(db, venue_id=VENUE, reason="Payment failed: card_declined"):
    db.execute(text("""UPDATE venues SET payment_status = 'suspended',
                              payment_suspension_reason = :r
                        WHERE id = :v"""), {"r": reason, "v": venue_id})
    db.commit()


def test_gather_reports_the_suspension(world):
    assert vd.gather(_raw(world), VENUE, PT_TODAY)["suspended"] is False
    _suspend(world)
    assert vd.gather(_raw(world), VENUE, PT_TODAY)["suspended"] is True


def test_the_empty_email_names_the_real_blocker(world):
    """Not "add some dates": the dates are not the blocker."""
    _suspend(world)
    built = vd.build(_raw(world), VENUE, PT_TODAY)
    note = built["variables"]["mode_note"]
    assert "SUSPENDED" in note
    assert "Payments" in note, "it does not say where to go"
    assert "worth five minutes" not in note


def test_the_add_dates_button_is_replaced_not_merely_annotated(world):
    """A correct sentence above a button that walls the reader is still a
    dead button."""
    _suspend(world)
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    assert v["suspended"] == "1" and v["not_suspended"] == ""
    assert v["payments_url"].endswith("&tab=payments"), v["payments_url"]
    html = _render_nothing_new(v)
    assert "Add dates to my calendar" not in html, (
        "a suspended venue cannot post a date; the server refuses it")
    assert "Sort out payment" in html
    assert "worth five minutes" not in html, (
        "the advice survived even though the button did not")


def test_an_active_venue_still_gets_the_add_dates_button(world):
    """The half a careless fix breaks. Walling off a page the server
    allows is worse than saying nothing."""
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    assert v["suspended"] == "" and v["not_suspended"] == "1"
    html = _render_nothing_new(v)
    assert "Add dates to my calendar" in html
    assert "Sort out payment" not in html
    assert "worth five minutes" in html


def test_the_suspension_outranks_the_hidden_note(world):
    """A suspended venue told to switch itself back on has been given
    advice that will not work: the suspension is the blocker underneath
    either way, and it hides the venue regardless."""
    world.execute(text("UPDATE venues SET is_live = 0 WHERE id = :v"),
                  {"v": VENUE})
    world.commit()
    assert "HIDDEN" in vd.build(_raw(world), VENUE,
                                PT_TODAY)["variables"]["mode_note"]
    _suspend(world)
    note = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]["mode_note"]
    assert "SUSPENDED" in note and "Switch your venue back on" not in note


def test_the_populated_email_says_it_too(world):
    """The note is on both paths. A venue with nights on the calendar is
    the likelier suspension case -- that is how a charge failed."""
    _night(world, 6180, _d(3), draft=1)
    _suspend(world)
    note = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]["mode_note"]
    assert "SUSPENDED" in note


def test_an_unreadable_row_falls_to_not_suspended(world):
    """The note is a correction to otherwise-true copy, so the safe
    direction is the opposite of the clock helpers': telling an ACTIVE
    venue its account is suspended is the worse of the two errors."""
    class Boom:
        def execute(self, *a, **k):
            raise RuntimeError("no such column")
    data = vd.gather(Boom(), VENUE, PT_TODAY)
    assert data["suspended"] is False


def test_no_inverted_section_in_either_venue_template():
    """There is no `{{^var}}` pass, and sections do not nest."""
    from backend.email_templates import TEMPLATES
    import re
    for key in ("venue_weekly_update", "venue_weekly_nothing_new"):
        body = TEMPLATES[key]["body"]
        assert "{{^" not in body, key
        depth = 0
        for tag, name in re.findall(r"\{\{(#|/)(\w+)\}\}", body):
            depth += 1 if tag == "#" else -1
            assert depth in (0, 1), f"{key}: sections nest around {name}"
        assert depth == 0, f"{key}: an unclosed section"
        assert body.count("<table") == body.count("</table>"), (
            f"{key}: unbalanced table markup")


def test_the_hint_matches_what_the_sender_supplies():
    """A hint naming a variable the sender never passes tells admin to use
    something that mails as literal {{text}}."""
    import pathlib
    import re
    from backend.email_templates import TEMPLATES
    # REPOINTED 2026-12-16: the hand-written TEMPLATE_VARS map this read
    # is gone -- 25 of its 61 entries named a variable the body does not
    # have -- and the admin guide is DERIVED from the body, so
    # hint == body now holds for all 90 templates by construction. See
    # tests/test_the_admin_hint_is_the_body.py.
    for key in ("venue_weekly_update", "venue_weekly_nothing_new"):
        tpl = TEMPLATES[key]
        declared = set(re.findall(r"\{\{#?/?(\w+)\}\}",
                                  tpl["body"] + tpl["subject"]))
        assert declared, (
            f"{key} declares no variables, so the admin variables guide is "
            f"hidden and an operator is shown nothing to work with")


def test_the_fallback_body_branches_too(world):
    """The fresh-database / blanked-row path. A fallback that tells a
    suspended venue the wrong thing is the bug surviving in the one place
    nobody reads -- and `create_gig` refuses it either way."""
    world.execute(text("DELETE FROM email_templates WHERE template_key = :k"),
                  {"k": vd.EMPTY_TEMPLATE_KEY})
    world.commit()
    _suspend(world)
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    _subj, body = vd._render(_raw(world), v, empty=True)
    assert "Sort out payment" in body
    assert "Add dates to my calendar" not in body
    assert "Nothing reaches an artist" not in body
    assert "tab=payments" in body


def test_the_fallback_still_says_add_dates_to_an_active_venue(world):
    world.execute(text("DELETE FROM email_templates WHERE template_key = :k"),
                  {"k": vd.EMPTY_TEMPLATE_KEY})
    world.commit()
    v = vd.build(_raw(world), VENUE, PT_TODAY)["variables"]
    _subj, body = vd._render(_raw(world), v, empty=True)
    assert "Add dates to my calendar" in body
    assert "Sort out payment" not in body
    assert "Nothing reaches an artist" in body


# ── the subject and the heading must not claim a state we do not have ───
#
# Found 2026-12-01 by rendering Monday's three real emails and reading
# them. All three said something the body then corrected.


def test_the_subject_does_not_call_the_gap_count_open(world):
    """`attention_count` counts every kind of gap, and "open" is a STATE
    this platform has: it means an artist can book it.

    Three of the five kinds are not that. A DRAFT is invisible to artists.
    At a `venue_books` venue `booking_mode.block_direct_booking` 409s an
    artist on all three booking doors, so a picked-but-unsent night is the
    OPPOSITE of open. And at a HIDDEN venue nothing is visible to anybody
    -- the body says so, but the subject line is what gets read in the
    inbox first.
    """
    from backend.email_templates import TEMPLATES
    sub = TEMPLATES["venue_weekly_update"]["subject"]
    assert "{{attention_count}}" in sub, "the count left the subject"
    assert "open" not in sub.lower(), (
        f"the subject calls the gap count 'open': {sub!r}")


def test_the_code_fallback_subject_says_the_same(world):
    """The inline fallback is the fresh-database path, and a fallback that
    says the wrong thing is the bug surviving where nobody reads."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/services/venue_digest.py").read_text()
    i = src.index("fallback_subject = (f\"The next")
    stmt = src[i:src.index(")", src.index("attention_count", i))]
    assert "nights open" not in stmt, (
        "the fallback subject still calls the gap count 'open'")


def test_the_gap_heading_does_not_deny_the_artist_who_asked(world):
    """One of these row kinds reads *"{artist} asked -- waiting on you"*.
    The heading was "Still without an artist", which filed an artist who
    was literally waiting under a line saying there was not one -- an
    accurate-sounding sentence saying the opposite of the truth, inside
    one table."""
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["venue_weekly_update"]["body"]
    assert "without an artist" not in body.lower(), (
        "the gap table heading denies the act that asked")
    assert "Still to fill" in body, "the gap table lost its heading"


def test_an_ask_row_reads_correctly_under_that_heading(world):
    """Behavioural: the ask really does land in that table, so the
    heading above it really is the one being contradicted."""
    _ask_row(world, VENUE, _d(9))
    html = vd.render_attention(vd.gather(_raw(world), VENUE, PT_TODAY))
    assert "waiting on you" in html
    assert "The Act" in html


def test_every_gap_kind_sits_under_one_heading(world):
    """All five kinds share the table, which is why its heading has to be
    true of all five rather than of the common case."""
    _ask_row(world, VENUE, _d(20))
    _night(world, 6190, _d(2), draft=1)
    _night(world, 6191, _d(3))
    html = vd.render_attention(vd.gather(_raw(world), VENUE, PT_TODAY))
    assert "Not published" in html          # draft
    assert "nobody has booked it" in html   # open, artist_books venue
    assert "waiting on you" in html         # the ask
    assert html.count("<tr") >= 3


# ── the file is canonical and the DB is runtime, so the sync must UPDATE ─

def test_the_template_sync_updates_an_existing_row(world):
    """Load-bearing, and leaned on all day: `email_templates.py` is
    canonical and `_populate_email_templates` syncs file -> DB at startup.

    It has to be an UPSERT. As `INSERT OR IGNORE` it would add new keys
    and silently ignore every EDIT to an existing one -- so a fix to a
    template body would look applied, pass every file-reading test, and
    never reach an inbox. That is the same verb mistake
    `test_the_settlement_also_reaches_the_phone.py` made with
    `platform_settings` earlier the same week, where `OR IGNORE` lost to
    `setup_database`'s own seeded defaults.
    """
    import ast
    import pathlib
    import re
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/db.py").read_text()
    # Sliced by the AST, not from one `def` to the next. This function is
    # the LAST top-level def in `db.py` -- everything after it is nested
    # inside `if _IS_POSTGRES:` and therefore indented -- so a `\ndef `
    # search finds nothing and the slice raises. CLAUDE.md's rule: never
    # slice def-to-def; it widens or truncates silently, and here it did
    # both at once.
    fn = None
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.FunctionDef)
                and node.name == "_populate_email_templates"):
            fn = ast.get_source_segment(src, node) or ""
            break
    assert fn, "_populate_email_templates is gone -- has the sync moved?"
    assert "INSERT INTO email_templates" in fn
    assert "ON CONFLICT(template_key) DO UPDATE" in fn, (
        "the template sync no longer updates an existing row, so every "
        "edit to an existing template is silently inert in production")
    for col in ("subject", "body"):
        assert re.search(rf"{col}\s*=\s*excluded\.{col}", fn), (
            f"the sync does not refresh `{col}` on conflict")
    assert "INSERT OR IGNORE" not in fn
