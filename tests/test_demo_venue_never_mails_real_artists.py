"""A demo venue's mail goes to the admin, never to real artists.

2026-11-12. The owner pressed "Remind Artists Now" on gig 629 at
**Venue Demo** (`is_test=1`) and it resolved six recipients — on a
platform where every venue is a demo and **18 of 26 artists are real
musicians who signed up**. Nothing arrived only because a separate bug
had the mail transport switched off; fixing that bug would have turned a
silent no-op into a blast to real people about a gig that does not exist.

The first fix filtered the recipient query to `is_test` artists. Safe,
and useless: the eight demo artists are display-only records —
`(Fake Artist)` in the name, `user_id` NULL, no account, no address — so
a demo venue reached **nobody**, the dialog read "0 artists", and the
feature could not be shown or filmed.

The owner's rule replaced it:

    "Making a Demo setting in the admin Directory/Venues page, so admin
     can turn a new venue into a demo venue if wants to? Then, only admin
     user gets emails from these sites? this makes the most sense"

So the recipient list stays honest — the venue sees the real artists and
the counts mean something — and DELIVERY is redirected to the platform
admin with the intended recipient named in the subject.
"""
import pytest
from sqlalchemy import text

from backend.services import demo_mail
from backend.services import gig_reminders as gr


@pytest.fixture
def stage(db, seed_entities):
    db.execute(text("UPDATE venues SET is_test = 1 WHERE id = 20"))
    # A SEPARATE admin user. The first draft marked user 1 as admin, and
    # user 1 owns Alice Band — so the artist's own address was the admin
    # address and the redirect test passed whether or not it fired.
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash, is_admin)
        VALUES (99, 'Platform', 'Admin', 'admin@gigsfill.com', 'x', 'true')"""))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (20, 10, 'approved')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status)
        VALUES (700, 20, '2099-01-01', '20:00', '23:00', 300, 'open')"""))
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay,
                               status, artist_type)
        VALUES (700, 1, '20:00', '23:00', 300, 'open', 'solo')"""))
    db.commit()
    return {"id": 700, "venue_id": 20, "date": "2099-01-01",
            "artist_type": "solo", "band_formats": None, "styles": None}


# ── the list stays honest ─────────────────────────────────────────────────

def test_a_demo_venue_still_sees_its_real_recipients(db, stage):
    """The first fix muted this to nothing, which made the dialog read
    "0 artists" and the feature unusable. The venue is reviewing who would
    be contacted; that list has to be real."""
    out = gr.build_recipients(db, stage, want_preferred=True, want_radius=False)
    assert [r["name"] for r in out["preferred"]] == ["Alice Band"]


# ── delivery is redirected ────────────────────────────────────────────────

def test_mail_for_a_demo_venue_goes_to_the_admin(db, stage):
    assert demo_mail.redirect_for_venue(db, 20) == "admin@gigsfill.com"


def test_a_real_venue_is_not_redirected(db, stage):
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    db.commit()
    assert demo_mail.redirect_for_venue(db, 20) is None


def test_a_demo_venue_with_no_admin_fails_closed(db, stage):
    """False, not None. None means "send normally", which here would mean
    mailing real musicians about a gig that does not exist."""
    db.execute(text("UPDATE users SET is_admin = 'false'"))
    db.commit()
    assert demo_mail.redirect_for_venue(db, 20) is False


def test_is_admin_is_text_so_false_must_not_pass(db, stage):
    """`is_admin` is TEXT in this schema. The literal string 'false' is
    truthy in Python and a plain WHERE is_admin would select it — the bug
    that shipped to production once already (see Changelog 2026-05-04)."""
    db.execute(text("UPDATE users SET is_admin = 'false' WHERE id = 99"))
    db.commit()
    assert demo_mail.admin_address(db) is None


def test_the_subject_names_who_it_was_really_for():
    out = demo_mail.label("Alice Band", "alice@example.com")
    assert out.startswith("[DEMO")
    assert "Alice Band" in out and "alice@example.com" in out


def test_the_send_addresses_the_admin_not_the_artist(db, stage, monkeypatch):
    """The whole point, at the one place a message gets an address."""
    captured = []
    import backend.email_service as es
    # **kw, because the transport now also takes template_key/user_id for
    # the admin email log. A stub with a fixed signature raises TypeError,
    # which the caller swallows as a send failure.
    monkeypatch.setattr(es, "_smtp_send",
                        lambda h, p, u, pw, msg, **kw: captured.append(msg))
    monkeypatch.setattr(gr, "_smtp", lambda db_: {
        "server": "x", "port": 465, "user": "u", "password": "p",
        "from": "GigsFill <booking@gigsfill.com>",
        "from_email": "booking@gigsfill.com"})
    db.execute(text(
        "INSERT INTO email_templates (template_key, subject, body) "
        "VALUES ('venue_gig_reminder', 'Gig at {{venue_name}}', '<p>hi</p>')"))
    db.commit()

    rec = gr.build_recipients(db, stage, want_preferred=True, want_radius=False)
    gig = dict(stage, venue_name="Bobs Bar")
    gr.send_reminder_emails(db, gig, rec, note="")

    assert captured, "nothing was sent"
    artist_email = db.execute(text(
        "SELECT u.email FROM artists a JOIN users u ON u.id = a.user_id "
        "WHERE a.id = 10")).scalar()
    assert artist_email != "admin@gigsfill.com", (
        "the fixture must not give the artist the admin's address, or this "
        "test passes whether or not the redirect fires")
    for msg in captured:
        assert msg["To"] == "admin@gigsfill.com", msg["To"]
        assert msg["Subject"].startswith("[DEMO")


def test_a_demo_venue_with_no_admin_sends_nothing_at_all(db, stage, monkeypatch):
    captured = []
    import backend.email_service as es
    # **kw, because the transport now also takes template_key/user_id for
    # the admin email log. A stub with a fixed signature raises TypeError,
    # which the caller swallows as a send failure.
    monkeypatch.setattr(es, "_smtp_send",
                        lambda h, p, u, pw, msg, **kw: captured.append(msg))
    monkeypatch.setattr(gr, "_smtp", lambda db_: {
        "server": "x", "port": 465, "user": "u", "password": "p",
        "from": "f", "from_email": "f@x.com"})
    db.execute(text("UPDATE users SET is_admin = 'false'"))
    db.execute(text(
        "INSERT INTO email_templates (template_key, subject, body) "
        "VALUES ('venue_gig_reminder', 's', 'b')"))
    db.commit()
    rec = gr.build_recipients(db, stage, want_preferred=True, want_radius=False)
    assert gr.send_reminder_emails(db, dict(stage, venue_name="x"), rec, "") == 0
    assert captured == []


def test_a_real_venue_still_reaches_its_artist(db, stage, monkeypatch):
    """The redirect must not become a blanket mute once real venues exist."""
    captured = []
    import backend.email_service as es
    # **kw, because the transport now also takes template_key/user_id for
    # the admin email log. A stub with a fixed signature raises TypeError,
    # which the caller swallows as a send failure.
    monkeypatch.setattr(es, "_smtp_send",
                        lambda h, p, u, pw, msg, **kw: captured.append(msg))
    monkeypatch.setattr(gr, "_smtp", lambda db_: {
        "server": "x", "port": 465, "user": "u", "password": "p",
        "from": "f", "from_email": "f@x.com"})
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    db.execute(text(
        "INSERT INTO email_templates (template_key, subject, body) "
        "VALUES ('venue_gig_reminder', 's', 'b')"))
    db.commit()
    artist_email = db.execute(text(
        "SELECT u.email FROM artists a JOIN users u ON u.id = a.user_id "
        "WHERE a.id = 10")).scalar()
    rec = gr.build_recipients(db, stage, want_preferred=True, want_radius=False)
    gr.send_reminder_emails(db, dict(stage, venue_name="x"), rec, "")
    assert [m["To"] for m in captured] == [artist_email]


def test_the_scheduler_blasts_still_carry_their_own_guard():
    """Those exclude test venues at the query. Different mechanism, same
    intent; if they ever lose it, the redirect is the only thing left."""
    from pathlib import Path
    sched = (Path(__file__).resolve().parents[1] / "backend/scheduler.py").read_text()
    assert sched.count("COALESCE(v.is_test, 0) = 0") >= 2


# ── the Email Center ──────────────────────────────────────────────────────
#
# The second place a venue mails artists on purpose. It already scopes
# recipients to artists the venue has a relationship with (preferred, or
# ever booked here), which is a real guard against mass-mailing strangers
# -- but a DEMO venue's relationships are seeded and the artists on the
# other end are real people. Same redirect, same reasons.


def test_the_email_center_redirects_for_a_demo_venue():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/routes/venue_emails.py").read_text()
    fn = src[src.index("async def send_venue_email"):]
    assert "demo_mail.redirect_for_venue(db, venue_id)" in fn
    assert "_to = _redirect or artist['email']" in fn


def test_the_email_center_fails_closed_without_an_admin():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/routes/venue_emails.py").read_text()
    assert "if _redirect is False:" in src
    assert "nothing was sent" in src


def test_the_email_center_module_has_the_logger_it_uses():
    """The redirect logs. A module-level `logger` did not exist here, so
    the log line would have raised NameError on the first demo send --
    i.e. exactly when the guard mattered."""
    import backend.routes.venue_emails as m
    assert hasattr(m, "logger")
    from pathlib import Path
    src = Path(m.__file__).read_text()
    assert src.count("logger.") >= 1


# ── the cancellation blast ────────────────────────────────────────────────
#
# THE SENDER THAT ACTUALLY FIRED (2026-12-04).
#
# `routes/gigs.fire_cancelled_gig_blast` is the third place a venue mails
# artists it has not booked, and it was on neither guard. The two that
# exist cover different files: `tests/test_test_venue_never_blasts.py`
# keeps a registry called SOLICITING, and every entry in it names
# `backend/scheduler.py` or `backend/services/open_gig_digest.py`; the
# redirect above was wired into `services/gig_reminders`, the Email
# Center and the recipient dialog. A cancellation blast is in neither
# set, so the rule both files assert in their own docstrings -- *a venue
# flagged `is_test` must never solicit a real artist* -- was simply not
# true of it, and a green suite said otherwise.
#
# What it cost: 04:16 on 2026-12-04, a cancelled slot on gig 632 at
# **Venue Demo** (`is_test = 1`) mailed `marctahler@me.com` -- a real
# musician in Los Angeles -- *"Last-minute gig available near you -
# Venue Demo on Friday, December 4, 2026"*. The preferred half of the
# same run was harmless only because the two acts in range happened to
# be the owner's own.
#
# Both tests below drive the real function. The real-venue one is the
# POSITIVE CONTROL and is not optional: this fixture has to be rich
# enough for the blast to reach the end, or the demo assertion passes on
# an early return and tests nothing. That is the failure shape this file
# already warns about twice.


@pytest.fixture
def blast_stage(db, stage):
    """Enough for `fire_cancelled_gig_blast` to run to its sends.

    Gig 700 from `stage` is at 2099-01-01, which is thousands of days
    out and outside every window; this one is three days away, inside
    `open_gig_1w`.
    """
    from datetime import date as _date, timedelta as _td
    soon = (_date.today() + _td(days=3)).isoformat()
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type)
        VALUES (701, 20, :d, '20:00', '23:00', 300, 'open', 'solo')"""),
               {"d": soon})
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (701, 1, '20:00', '23:00', 300, 'open', 'solo')"""))
    # The artist must match on type or the preferred loop skips it.
    db.execute(text("UPDATE artists SET artist_type = 'solo' WHERE id = 10"))
    # BOTH HALVES, because the half that leaked was the radius one.
    #
    # The first version of this fixture gave the gig's venue no
    # coordinates, so `fire_cancelled_gig_blast` returned before the
    # radius loop ever ran -- and a mutation addressing `ra["email"]`
    # directly, which IS the 2026-12-04 bug, passed every behavioral
    # test in this section. A venue with coordinates, a nearby artist who
    # is NOT on the preferred roster, and `cancel_notify_all_enabled` are
    # what make the second loop execute.
    db.execute(text("UPDATE venues SET latitude = 36.16, longitude = -86.78 "
                    " WHERE id = 20"))
    db.execute(text("UPDATE artists SET artist_type = 'solo', "
                    "       latitude = 36.17, longitude = -86.79 "
                    " WHERE id = 11"))
    # Keyed on the WINDOW. `fire_cancelled_gig_blast` picks the tightest
    # window covering the gig (3 days out -> `open_gig_1w`) and reads
    # `cancel_notify_all_enabled` off THAT row; a row with no
    # `notification_key` matches nothing and the per-window default for
    # `open_gig_1w` has the radius blast OFF, which is how the first
    # draft of this fixture ran only the preferred half.
    db.execute(text("""
        INSERT INTO venue_email_notifications
               (venue_id, notification_key, cancel_notify_preferred,
                cancel_notify_all_enabled, cancel_notify_all_radius)
        VALUES (20, 'open_gig_1w', 1, 1, 25)"""))
    db.execute(text("""
        INSERT INTO email_templates (template_key, subject, body)
        VALUES ('cancelled_gig_preferred_blast',
                'Gig opened at {{venue_name}}', '<p>book it</p>'),
               ('cancelled_gig_radius_blast',
                'Last-minute gig near you - {{venue_name}}',
                '<p>nearby</p>')"""))
    db.execute(text("""
        INSERT INTO platform_settings (setting_key, setting_value)
        VALUES ('platform_email', 'booking@gigsfill.com'),
               ('platform_email_password', 'x'),
               ('platform_smtp_server', 'smtp.zoho.com'),
               ('platform_smtp_port', '465')"""))
    db.commit()
    return {"gig_id": 701, "venue_id": 20}


def _real_addresses(db):
    """The preferred act's address and the nearby non-preferred one's.

    Returned as a pair so every test in this section asserts against both
    halves of the blast; a test that knows only about artist 10 cannot
    see the radius loop at all.
    """
    return [db.execute(text(
        "SELECT u.email FROM artists a JOIN users u ON u.id = a.user_id "
        "WHERE a.id = :a"), {"a": a}).scalar() for a in (10, 11)]


def _capture_blast(monkeypatch):
    captured = []
    import backend.email_service as es
    # **kw: the transport takes template_key/user_id, and a fixed-arity
    # stub raises TypeError which the blast swallows as a send failure --
    # which would read as "nothing was sent" and pass the demo test for
    # the wrong reason.
    monkeypatch.setattr(es, "_smtp_send",
                        lambda h, p, u, pw, msg, **kw: captured.append(msg))
    return captured


def test_the_cancellation_blast_reaches_a_real_venues_artist(
        db, blast_stage, monkeypatch):
    """POSITIVE CONTROL. Without this the test below proves nothing."""
    from backend.routes.gigs import fire_cancelled_gig_blast
    captured = _capture_blast(monkeypatch)
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    db.commit()
    pref_email, radius_email = _real_addresses(db)
    fire_cancelled_gig_blast(db, 701, 20, skip_waitlist_check=True)
    addressed = sorted(m["To"] for m in captured)
    assert addressed == sorted([pref_email, radius_email]), (
        "the blast did not reach BOTH a preferred artist and a nearby "
        "non-preferred one at a REAL venue. Whichever half is missing is a "
        "half the demo tests below cannot see -- and the radius half is the "
        f"one that leaked on 2026-12-04. Addressed: {addressed}")
    assert not any(m["Subject"].startswith("[DEMO") for m in captured)


def test_the_cancellation_blast_redirects_for_a_demo_venue(
        db, blast_stage, monkeypatch):
    """The leak of 2026-12-04, pinned."""
    from backend.routes.gigs import fire_cancelled_gig_blast
    captured = _capture_blast(monkeypatch)
    reals = _real_addresses(db)
    assert "admin@gigsfill.com" not in reals, (
        "the fixture must not give an artist the admin's address, or this "
        "passes whether or not the redirect fires")
    fire_cancelled_gig_blast(db, 701, 20, skip_waitlist_check=True)
    assert len(captured) == 2, (
        "both halves must still RUN -- recipient resolution stays honest and "
        "only DELIVERY moves, so the owner can read what would have gone "
        f"out. Got {len(captured)} message(s)")
    for msg in captured:
        assert msg["To"] == "admin@gigsfill.com", msg["To"]
        assert msg["Subject"].startswith("[DEMO"), msg["Subject"]
        assert any(r in msg["Subject"] for r in reals), (
            "a redirected inbox needs the real recipient named, or it is a "
            "pile of identical messages")
    # One subject per real act, so neither half is silently dropped.
    named = sorted(r for r in reals
                   if any(r in m["Subject"] for m in captured))
    assert named == sorted(reals), (
        f"only {named} were named; both halves must be represented")


def test_the_demo_venue_with_no_admin_blasts_nobody(
        db, blast_stage, monkeypatch):
    """Fails CLOSED. The one direction this may not get wrong."""
    from backend.routes.gigs import fire_cancelled_gig_blast
    captured = _capture_blast(monkeypatch)
    db.execute(text("UPDATE users SET is_admin = 'false'"))
    db.commit()
    fire_cancelled_gig_blast(db, 701, 20, skip_waitlist_check=True)
    assert captured == [], (
        "a demo venue with no admin address fell through to the real "
        "recipient list")


def test_the_blast_resolves_the_redirect_once():
    """Both halves read ONE lookup.

    The radius send sits ~200 lines below the preferred one in the same
    function. A second `redirect_for_venue` call down there is the
    half-fix this split invites -- and the half that leaked was the
    radius one.
    """
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/routes/gigs.py").read_text()
    i = src.index("def fire_cancelled_gig_blast")
    j = src.index("\ndef ", i + 10)
    body = src[i:j]
    assert body.count("redirect_for_venue") == 1, (
        "fire_cancelled_gig_blast resolves the demo redirect more than "
        "once; resolve it at the top and let both loops read it")
    # Both send sites must consult it. `_blast_to or <row>["email"]` is
    # the shape; a bare row address is the bug.
    assert body.count('_blast_to or') == 2, (
        "one of the two send sites addresses the artist row directly")
