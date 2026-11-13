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
