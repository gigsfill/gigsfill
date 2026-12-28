"""The settlement emails had no text message and left no activity row.

2026-11-18, after the review ask moved onto the settlement moment. Two
gaps, both of the same shape as the ones that moved it:

  * **SMS.** `EmailService._dispatch_sms` was the ONLY place SMS was ever
    sent from, and `payout_scheduler` does not go through EmailService --
    it renders and sends over its own transport (`_send_html_email`). So
    `venue_payment_charged` and `artist_payment_sent`, which have had a
    Text toggle in the profile UI since SMS shipped and short templates
    waiting in `SMS_TEMPLATES`, had **no sender at all**. Ticking that box
    bought a text that could never arrive.

  * **The activity row.** The artist has had an in-app notification per
    payout since the May audit (`payout_paid`). The venue had only the
    email -- so a venue whose card was charged found nothing in its
    Activity Center, and nothing *anywhere* if it had switched the charge
    email off.

And one more, found while wiring the first: `texting_enabled`, the admin
master switch in Platform Settings -> Text Settings, gated only the SETUP
FORM. `/api/public/texting-status` hides the carrier picker, but nothing
on the send path read it, so a user who had already stored a carrier kept
getting texts after the owner switched texting off. It is checked in
`SmsService.__init__` now, which is the one gate every sender shares.
"""
import ast
import datetime as _dt
import os
import pathlib
import sqlite3

import pytest

from backend import sms_service as ss


# ── a database built by production's own setup_database() ─────────────────
#
# In a SUBPROCESS, for the reason test_every_act_on_the_gig.py gives:
# `backend/db.py` reads its path once at import. These paths open their own
# sessions (`SessionLocal`) and touch `platform_settings`, `sms_preferences`,
# `entity_users` and `notifications`, so the hand-maintained fixture schema
# is not enough.

def _platform_today():
    """Today in the PLATFORM's timezone, which is the clock the code uses.

    2026-11-19: three tests in this suite failed for eight hours a night and
    nobody had seen it, because they seeded gig dates with `date.today()` —
    the process clock, and this server runs UTC — while
    `review_links.platform_now` compares against `America/Los_Angeles`.
    Between UTC midnight and Pacific midnight the two disagree by a day, so
    a gig seeded "today" was tomorrow as far as the code was concerned and
    `gig_has_ended` correctly answered False. The assertion failing read
    `'2026-11-19 01:00' < '2026-11-18 16:14'`.

    Seed with the clock the code reads, or the test is asking a different
    question after 16:00 Pacific than it asks at noon.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo
    return _dt.datetime.now(ZoneInfo("America/Los_Angeles")).date()


@pytest.fixture(scope="module")
def fresh():
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-sms-")
    path = os.path.join(tmp, "sms.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    yield {"path": path, "Session": sessionmaker(bind=engine)}
    engine.dispose()


def _seed_cast(path):
    """The settings, the venue and the two acts -- everything shared by the
    whole module, and safe to re-run.

    **The settings are REPLACE, not IGNORE, and that is the whole of a
    four-test ordering bug (2026-12-01).** `setup_database` seeds
    `platform_settings` itself, including `platform_email` and
    `platform_email_password` as EMPTY STRINGS -- which is correct in
    production (see the blank-password rule) and fatal to `INSERT OR
    IGNORE`: the rows already exist, so the insert is silently dropped and
    `SmsService.enabled` stays False for want of an SMTP username. No text
    is ever sent and the assertions read as a bug in the sender.

    The module passed anyway, because
    `test_the_master_switch_turns_the_sending_off_not_just_the_setup_form`
    runs first and uses `INSERT OR REPLACE` on those same keys. So four
    later tests were resting on another test's leftover state: green as a
    file, red whenever one was run alone or caught in a `-k` selection,
    which is how this surfaced.

    `setting_key` is UNIQUE, so REPLACE is the right verb for a value this
    fixture means to FORCE. The rows below stay IGNORE: nothing else seeds
    a user, a venue or an artist, and re-running must not disturb ids other
    tests hold.
    """
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript("""
        INSERT OR REPLACE INTO platform_settings (setting_key, setting_value) VALUES
            ('platform_smtp_server', 'smtp.test'),
            ('platform_smtp_port',   '587'),
            ('platform_email',       'mail@gigsfill.test'),
            ('platform_email_password', 'pw'),
            ('texting_enabled',      'true'),
            ('site_url',             'https://gigsfill.test');
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password,
                                     phone, sms_carrier)
        VALUES (9601, 'Vee', 'Nue',  'venue@sms.test',  'h', '615-555-0101', 'att'),
               (9602, 'Op',  'Ener', 'opener@sms.test', 'h', '615-555-0102', 'att'),
               (9603, 'Head','Liner','head@sms.test',   'h', '615-555-0103', 'att');
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
        VALUES (9701, 9601, 'Rock & Roll Room', 'Nashville', 'TN');
        INSERT OR IGNORE INTO artists (id, user_id, name, city, state)
        VALUES (9801, 9602, 'Fifty Proof',  'Nashville', 'TN'),
               (9802, 9603, 'Fridays Past', 'Nashville', 'TN');
        INSERT OR IGNORE INTO sms_preferences (user_id, notification_type, enabled)
        VALUES (9601, 'venue_payment_charged', 1),
               (9602, 'artist_payment_sent',   1),
               (9603, 'artist_payment_sent',   1);
    """)
    conn.commit()
    return conn


def _seed(path, gig_id, parent_id, days_ago=1):
    """A charged two-act night, both sides reachable by phone.

    One `venue_charge` parent with `artist_id` NULL and one `artist_payout`
    child per act -- the real shape of a paid multi-act night.
    """
    d = (_platform_today() - _dt.timedelta(days=days_ago)).isoformat()
    conn = _seed_cast(path)
    conn.executescript(f"""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status,
                          title, is_multi_slot)
        VALUES ({gig_id}, 9701, '{d}', '19:00', '22:00', 0, 'booked',
                'Live Music', 1);
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '19:00', '20:00', 10.00, 'booked', 9801),
               ({gig_id * 10 + 2}, {gig_id}, 2, '20:00', '22:00', 15.00, 'booked', 9802);
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES ({parent_id}, {gig_id}, NULL, 'venue_charge', 'charged',
                2500, 2750, 0, 250);
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             parent_transaction_id, to_user_id)
        VALUES ({parent_id + 1}, {gig_id}, 9801, 'artist_payout', 'scheduled',
                1000, 0, 1000, 0, {parent_id}, 9602),
               ({parent_id + 2}, {gig_id}, 9802, 'artist_payout', 'scheduled',
                1500, 0, 1500, 0, {parent_id}, 9603);
    """)
    conn.commit()
    conn.row_factory = sqlite3.Row
    return conn


@pytest.fixture
def night(fresh, monkeypatch):
    """Seed a settled night, with every send intercepted.

    Closed on teardown: one file is shared by the whole module, and a
    connection left holding a transaction locks the next test out.
    """
    import backend.db as bdb
    import backend.email_service as bes
    import backend.payout_scheduler as ps

    monkeypatch.setenv("GIGSFILL_SECRET_KEY", "k" * 64)
    # Both the SMS fan-out and the venue notification open their own
    # session; point it at this file. The imports are inside the functions,
    # so patching the module attribute is enough.
    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])

    texts, mails = [], []
    monkeypatch.setattr(bes, "_smtp_send",
                        lambda server, port, user, pw, msg, **kw: texts.append(
                            {"to": msg["To"],
                             "body": msg.get_payload(decode=True).decode()}))
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda settings, to, subject, body, **_kw: mails.append(
                            {"to": to, "subject": subject, "body": body}))
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: True)

    opened = []

    def _go(gig_id, parent_id):
        opened.append(_seed(fresh["path"], gig_id, parent_id))
        return opened[-1]

    _go.texts = texts
    _go.mails = mails
    yield _go
    for c in opened:
        c.close()


def _session(fresh):
    return fresh["Session"]()


# ── the fixture's own settings have to stick ─────────────────────────────

def test_the_seeded_settings_survive_setup_databases_defaults(fresh):
    """The guard for a four-test ordering bug (2026-12-01).

    `setup_database` seeds `platform_settings` itself, `platform_email` and
    `platform_email_password` as EMPTY STRINGS -- correct in production,
    fatal to `INSERT OR IGNORE`, which then silently drops this module's
    values and leaves `SmsService.enabled` False for want of an SMTP
    username. Four tests asserted on texts that were never sent and passed
    only because `test_the_master_switch...` runs earlier and uses `INSERT
    OR REPLACE` on the same keys: green as a file, red whenever one was run
    alone or caught in a `-k` selection.

    This asserts the fixture's intent directly and FIRST, so a revert to
    `OR IGNORE` fails here -- with the reason -- instead of four tests
    failing somewhere else with an empty list.
    """
    from sqlalchemy import text as sa_text
    _seed_cast(fresh["path"]).close()
    db = _session(fresh)
    try:
        got = dict(db.execute(sa_text(
            "SELECT setting_key, setting_value FROM platform_settings "
            " WHERE setting_key IN ('platform_email', "
            "'platform_email_password', 'platform_smtp_server', "
            "'texting_enabled')")).fetchall())
        assert got.get("platform_email") == "mail@gigsfill.test", got
        assert got.get("platform_email_password") == "pw", (
            "the fixture's password lost to setup_database's empty default, "
            "so every SMS assertion in this file is vacuous: %r" % (got,))
        assert got.get("texting_enabled") == "true", got
        assert ss.SmsService(db).enabled is True, (
            "SMS is off with the master switch on, which means the SMTP "
            "settings this fixture forces did not take")
    finally:
        db.close()


# ── the admin master switch ───────────────────────────────────────────────

def test_the_master_switch_turns_the_sending_off_not_just_the_setup_form(fresh):
    """It gated `/api/public/texting-status`, which only hides the carrier
    picker. A user who had already stored a carrier kept getting texts."""
    from sqlalchemy import text as sa_text
    db = _session(fresh)
    try:
        db.execute(sa_text(
            "INSERT OR REPLACE INTO platform_settings (setting_key, setting_value)"
            " VALUES ('platform_smtp_server', 'smtp.test'),"
            "        ('platform_email', 'mail@gigsfill.test'),"
            "        ('platform_email_password', 'pw'),"
            "        ('texting_enabled', 'false')"))
        db.commit()
        assert ss.texting_enabled(db) is False
        assert ss.SmsService(db).enabled is False, "SMTP is configured, so this " \
            "can only be the master switch"

        db.execute(sa_text("UPDATE platform_settings SET setting_value = 'true' "
                           "WHERE setting_key = 'texting_enabled'"))
        db.commit()
        assert ss.texting_enabled(db) is True
        assert ss.SmsService(db).enabled is True
    finally:
        db.close()


def test_a_missing_switch_reads_as_off(fresh):
    """Matching `/api/public/texting-status`, which defaults to false. SMS is
    an add-on to email, never the only copy of anything, so silence is the
    safe default."""
    from sqlalchemy import text as sa_text
    db = _session(fresh)
    try:
        db.execute(sa_text("DELETE FROM platform_settings "
                           "WHERE setting_key = 'texting_enabled'"))
        db.commit()
        assert ss.texting_enabled(db) is False
        db.execute(sa_text(
            "INSERT INTO platform_settings (setting_key, setting_value) "
            "VALUES ('texting_enabled', 'true')"))
        db.commit()
    finally:
        db.close()


def test_a_broken_settings_read_reads_as_off():
    class Boom:
        def execute(self, *a, **k):
            raise RuntimeError("no such table")
    assert ss.texting_enabled(Boom()) is False


# ── the fan-out ──────────────────────────────────────────────────────────

@pytest.fixture
def fanout(fresh, monkeypatch):
    """`notify_entity` against the real schema, with the transport spied."""
    import backend.email_service as bes
    _seed_cast(fresh["path"]).close()
    sent = []
    monkeypatch.setattr(bes, "_smtp_send",
                        lambda server, port, user, pw, msg, **kw: sent.append(
                            {"to": msg["To"],
                             "body": msg.get_payload(decode=True).decode()}))
    return sent


def test_an_unknown_template_key_sends_nothing(fresh, fanout):
    """Note what this does and does not prove. Deleting `notify_entity`'s
    own early return does NOT fail this test -- `send_sms` looks the key up
    again and refuses -- so that return is a short-circuit (it skips
    building an `SmsService`, which reads `platform_settings`), not the
    guard. The guard is inside `send_sms`, and this holds the OUTCOME
    whichever of the two is doing the work. Recorded as an equivalent
    mutant rather than chased."""
    db = _session(fresh)
    try:
        assert ss.notify_entity(db, 'venue', 9701, 'no_such_type', {}) == 0
        assert fanout == []
    finally:
        db.close()


def test_the_fan_out_reaches_a_venues_team_not_just_its_owner(fresh, fanout):
    """`_get_entity_emails` mails the whole team; a team member who set up
    texting asked to be told too."""
    from sqlalchemy import text as sa_text
    db = _session(fresh)
    try:
        db.execute(sa_text(
            "INSERT OR IGNORE INTO users (id, first_name, email, password, phone,"
            " sms_carrier) VALUES (9604, 'Side', 'side@sms.test', 'h',"
            " '615-555-0104', 'att')"))
        db.execute(sa_text(
            "INSERT OR IGNORE INTO entity_users (user_id, entity_type, entity_id)"
            " VALUES (9604, 'venue', 9701)"))
        db.execute(sa_text(
            "INSERT OR IGNORE INTO sms_preferences (user_id, notification_type,"
            " enabled) VALUES (9604, 'venue_payment_charged', 1)"))
        db.commit()
        n = ss.notify_entity(db, 'venue', 9701, 'venue_payment_charged',
                             {'total_charged': '27.50', 'artist_name': 'Fifty Proof',
                              'date': 'Nov 17'})
        assert n == 2, fanout
        assert sorted(m["to"] for m in fanout) == ["6155550101@txt.att.net",
                                                   "6155550104@txt.att.net"]
    finally:
        db.execute(sa_text("DELETE FROM entity_users WHERE user_id = 9604"))
        db.commit()
        db.close()


def test_a_user_with_no_carrier_is_skipped(fresh, fanout):
    from sqlalchemy import text as sa_text
    db = _session(fresh)
    try:
        db.execute(sa_text("UPDATE users SET sms_carrier = NULL WHERE id = 9601"))
        db.commit()
        assert ss.notify_entity(db, 'venue', 9701, 'venue_payment_charged',
                                {'total_charged': '27.50'}) == 0
        assert fanout == []
    finally:
        db.execute(sa_text("UPDATE users SET sms_carrier = 'att' WHERE id = 9601"))
        db.commit()
        db.close()


def test_the_users_own_preference_still_decides(fresh, fanout):
    """Opt-in, per type, per user — `send_sms` keeps that rule."""
    from sqlalchemy import text as sa_text
    db = _session(fresh)
    try:
        db.execute(sa_text("UPDATE sms_preferences SET enabled = 0 WHERE "
                           "user_id = 9601 AND notification_type = "
                           "'venue_payment_charged'"))
        db.commit()
        assert ss.notify_entity(db, 'venue', 9701, 'venue_payment_charged',
                                {'total_charged': '27.50'}) == 0
        assert fanout == []
    finally:
        db.execute(sa_text("UPDATE sms_preferences SET enabled = 1 WHERE "
                           "user_id = 9601 AND notification_type = "
                           "'venue_payment_charged'"))
        db.commit()
        db.close()


def test_the_fan_out_never_raises_on_a_bad_entity(fresh, fanout):
    """It is called after the email has already gone out."""
    db = _session(fresh)
    try:
        assert ss.notify_entity(db, 'venue', None, 'venue_payment_charged',
                                {'total_charged': '1.00'}) == 0
    finally:
        db.close()


def test_the_short_date_fits_a_text_message():
    """`format_email_date` gives "Saturday, November 15, 2026", a third of an
    SMS, and then the 160-char truncation eats the end of the sentence."""
    assert ss.sms_short_date("2026-11-15") == "Nov 15"
    assert ss.sms_short_date("2026-01-02") == "Jan 2"
    assert ss.sms_short_date(None) == ""
    assert ss.sms_short_date("not a date") == "not a date"


# ── the settlement emails, end to end ────────────────────────────────────

def _text_to(texts, addr):
    return [t["body"] for t in texts if t["to"] == addr]


def test_the_charge_email_also_texts_the_venue(night):
    """The gap: this module never reaches EmailService, where SMS is sent
    from, so the template had no sender at all."""
    import backend.payout_scheduler as ps
    conn = night(9001, 96001)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96001").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701)

    assert night.mails, "the email itself still goes"
    body = _text_to(night.texts, "6155550101@txt.att.net")
    assert len(body) == 1, night.texts
    assert "$27.50 charged" in body[0]
    # Both acts, read as a sentence, and the short date.
    assert "Fifty Proof and Fridays Past" in body[0]
    assert ss.sms_short_date(_platform_today() - _dt.timedelta(days=1)) in body[0]


def test_the_text_is_plain_not_the_emails_escaped_html(night):
    """The email paths pre-escape with `html.escape()`. An SMS is not HTML:
    the venue is called "Rock & Roll Room", not "Rock &amp; Roll Room"."""
    import backend.payout_scheduler as ps
    conn = night(9002, 96010)
    child = conn.execute("SELECT * FROM transactions WHERE id = 96011").fetchone()

    ps._send_payout_email(conn, child)

    body = _text_to(night.texts, "6155550102@txt.att.net")
    assert len(body) == 1, night.texts
    assert "Rock & Roll Room" in body[0]
    assert "&amp;" not in body[0]


def test_an_ampersand_in_an_act_name_arrives_as_an_ampersand(night):
    """The same point from the venue's side, where the act name is the only
    thing in the template that a person chose. The email escapes it because
    the email is HTML; the text message must not."""
    import backend.payout_scheduler as ps
    conn = night(9008, 96070)
    conn.execute("UPDATE artists SET name = 'Salt & Pine' WHERE id = 9801")
    conn.commit()
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96070").fetchone()
    try:
        ps._send_venue_charged_email(conn, txn, 9701)
        body = _text_to(night.texts, "6155550101@txt.att.net")[0]
        assert "Salt & Pine" in body
        assert "&amp;" not in body
        # ...and the email, which IS HTML, still escapes the same name.
        assert "Salt &amp; Pine" in night.mails[0]["body"]
    finally:
        conn.execute("UPDATE artists SET name = 'Fifty Proof' WHERE id = 9801")
        conn.commit()


def test_the_payout_email_also_texts_that_one_artist(night):
    """One text to the act being paid, not to the whole bill — each act gets
    its own payout email on its own child row."""
    import backend.payout_scheduler as ps
    conn = night(9003, 96020)
    child = conn.execute("SELECT * FROM transactions WHERE id = 96021").fetchone()

    ps._send_payout_email(conn, child)

    assert [t["to"] for t in night.texts] == ["6155550102@txt.att.net"]
    assert "$10.00 payout sent" in night.texts[0]["body"]


def test_a_venue_that_switched_the_charge_email_off_is_not_texted(night,
                                                                  monkeypatch):
    """Text is a companion to the email, not an alternative: EmailService
    returns before its own SMS dispatch when the type is switched off, and
    this path matches it."""
    import backend.payout_scheduler as ps
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: False)
    conn = night(9004, 96030)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96030").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701)

    assert night.mails == []
    assert night.texts == []


# ── the venue's activity row ──────────────────────────────────────────────

def _rows(conn, gig_id):
    return conn.execute(
        "SELECT user_id, notification_type, title, message FROM notifications "
        "WHERE gig_id = ? AND notification_type = 'venue_payment_charged' "
        "ORDER BY user_id", (gig_id,)).fetchall()


def test_the_venue_gets_an_activity_row_when_its_card_is_charged(night):
    """The artist side has had one per payout since the May audit
    (`payout_paid`); the venue had only the email."""
    import backend.payout_scheduler as ps
    conn = night(9005, 96040)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96040").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701)

    rows = _rows(conn, 9005)
    assert [r["user_id"] for r in rows] == [9601]
    assert rows[0]["title"] == "Payment Charged"
    assert "$27.50" in rows[0]["message"]
    assert "Fifty Proof and Fridays Past" in rows[0]["message"]


def test_the_activity_row_is_written_even_with_the_charge_email_switched_off(
        night, monkeypatch):
    """`_pref_enabled` is the EMAIL preference. The Activity Center is the
    record of what happened to this venue's money, not a message it
    subscribed to — switching the email off must not hide the charge."""
    import backend.payout_scheduler as ps
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: False)
    conn = night(9006, 96050)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96050").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701)

    assert night.mails == []
    assert len(_rows(conn, 9006)) == 1


def test_the_activity_row_reaches_the_whole_venue_team(night, fresh):
    import backend.payout_scheduler as ps
    conn = night(9007, 96060)
    conn.execute("INSERT OR IGNORE INTO users (id, first_name, email, password) "
                 "VALUES (9605, 'Team', 'team@sms.test', 'h')")
    conn.execute("INSERT OR IGNORE INTO entity_users (user_id, entity_type, "
                 "entity_id) VALUES (9605, 'venue', 9701)")
    conn.commit()
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96060").fetchone()
    try:
        ps._send_venue_charged_email(conn, txn, 9701)
        assert [r["user_id"] for r in _rows(conn, 9007)] == [9601, 9605]
    finally:
        conn.execute("DELETE FROM entity_users WHERE user_id = 9605")
        conn.commit()


# ── the structural guard ─────────────────────────────────────────────────
#
# What went wrong was not a wrong value, it was a template with nobody
# calling it. A key can only be reached through `send_notification_email`
# (EmailService, which dispatches SMS after the email) or `notify_entity`
# (the senders that bypass EmailService), so a new key with neither has no
# sender.

SENDERS = {
    # EmailService, type named at the call site
    'artist_gig_booked':         'EmailService',
    'artist_gig_cancelled':      'EmailService',
    'artist_preferred_approved': 'EmailService',
    'artist_preferred_denied':   'EmailService',
    'artist_preferred_revoked':  'EmailService',
    'venue_gig_booked':          'EmailService',
    'venue_gig_cancelled':       'EmailService',
    'venue_preferred_approved':  'EmailService',
    'venue_preferred_denied':    'EmailService',
    'venue_preferred_revoked':   'EmailService',
    # EmailService, type held in a loop variable over both sides
    # (routes/preferred_artists.py `for _side, _tmpl in (...)`)
    'artist_preferred_request':  'EmailService',
    'venue_preferred_request':   'EmailService',
    # payout_scheduler, which never touches EmailService
    'venue_payment_charged':     'notify_entity',
    'artist_payment_sent':       'notify_entity',
    # `venue_ach_processing` was here, gated on the
    # venue_payment_charged PREFERENCE via `pref_type`. The email and its
    # text were both removed on 2026-11-21 at the owner's request ("venue
    # got two emails, only need the final payment processed one"), so
    # there is no key left to map. `pref_type` itself is still exercised
    # below with a key that exists.
}


def test_every_sms_template_names_the_path_that_sends_it():
    """A roster, so adding a template forces an answer to "who sends it?".
    Both settlement keys sat here for months with nobody calling them."""
    assert set(ss.SMS_TEMPLATES) == set(SENDERS)


def _dispatch_calls(path):
    """Every string literal passed to a dispatch call in one module, with
    `from ... import notify_entity as _x` aliases resolved."""
    tree = ast.parse(pathlib.Path(path).read_text())
    names = {"send_notification_email", "notify_entity"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name in names and a.asname:
                    names.add(a.asname)
    out = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if (fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)) \
                not in names:
            continue
        for a in list(node.args) + [k.value for k in node.keywords]:
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                out.add(a.value)
    return out


def test_the_two_settlement_keys_are_really_dispatched():
    """Not "the string appears in the file" — it appeared there all along,
    as the template_key in a SELECT. It has to be an argument to a call
    that can reach `send_sms`."""
    sent = _dispatch_calls("backend/payout_scheduler.py")
    assert 'venue_payment_charged' in sent
    assert 'artist_payment_sent' in sent


def test_no_sms_key_is_left_without_a_dispatch_site():
    """The twelve EmailService keys, proven the same way. The two whose type
    is a loop variable have no literal at the call site, so they are
    exempted by name rather than silently passing."""
    LOOP_VAR = {'artist_preferred_request', 'venue_preferred_request'}
    seen = set()
    for f in pathlib.Path("backend").rglob("*.py"):
        if f.name == "sms_service.py":
            continue
        seen |= _dispatch_calls(f)
    missing = [k for k, who in SENDERS.items()
               if k not in seen and k not in LOOP_VAR]
    assert missing == [], missing
    # And the exempted pair really is dispatched from that loop.
    pa = pathlib.Path("backend/routes/preferred_artists.py").read_text()
    for k in LOOP_VAR:
        assert f'"{k}"' in pa or f"'{k}'" in pa
    assert "notification_type=_tmpl" in pa


# ── the bank-debit half ───────────────────────────────────────────────────
#
# 2026-11-18, the owner: *"of course ACH needs to be handled the same way
# credit cards do currently..."*
#
# A card charge is synchronous, so the card path WAS the only settlement
# path and could assume "your card has been charged". An ACH debit parks the
# parent in `charge_processing` and settles days later over the
# `payment_intent.succeeded` webhook -- which flipped the status, released
# the artists' payouts, and **told the venue nothing at all**, after
# `venue_ach_processing` had promised "We'll email you again once it
# clears". That silence also swallowed the venue's review ask, which rides
# the settlement email: the sweep's backstop only looks at gigs inside their
# own 7 days, and a debit over a holiday weekend can clear after that.

def _notif(conn, gig_id, ntype):
    return conn.execute(
        "SELECT user_id, title, message FROM notifications WHERE gig_id = ? "
        "AND notification_type = ? ORDER BY user_id", (gig_id, ntype)).fetchall()


def test_an_ach_debit_that_clears_tells_the_venue(night):
    """The promise `venue_ach_processing` makes, finally kept."""
    import backend.payout_scheduler as ps
    conn = night(9010, 96100)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96100").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701, via_ach=True)

    assert len(night.mails) == 1, night.mails
    body = night.mails[0]["body"]
    assert "your bank payment has cleared" in body
    assert "your card has been charged" not in body
    # The same receipt a card venue gets: the total and both acts.
    assert "27.50" in body
    assert "Fifty Proof" in body and "Fridays Past" in body


def test_the_card_wording_is_untouched(night):
    import backend.payout_scheduler as ps
    conn = night(9011, 96110)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96110").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701)

    body = night.mails[0]["body"]
    assert "your card has been charged" in body
    assert "bank payment" not in body


@pytest.mark.parametrize("via_ach", [False, True])
def test_neither_path_leaves_a_template_tag_in_the_body(night, via_ach):
    """The sentence became a `{{payment_sentence}}` variable, and a variable
    the sender forgets reaches the inbox as literal text -- that is exactly
    what four of these render paths did for months (Changelog 2026-11-18g).
    So: no `{{` survives either path."""
    import backend.payout_scheduler as ps
    gid, pid = (9012, 96120) if via_ach else (9013, 96130)
    conn = night(gid, pid)
    txn = conn.execute("SELECT * FROM transactions WHERE id = ?", (pid,)).fetchone()

    ps._send_venue_charged_email(conn, txn, 9701, via_ach=via_ach)

    body = night.mails[0]["body"]
    assert "{{" not in body and "}}" not in body, [
        l for l in body.splitlines() if "{{" in l]


def test_a_cleared_bank_payment_texts_and_logs_like_a_card(night):
    import backend.payout_scheduler as ps
    conn = night(9014, 96140)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96140").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701, via_ach=True)

    # The text: same template as a card charge, because by now it IS charged.
    body = _text_to(night.texts, "6155550101@txt.att.net")
    assert len(body) == 1, night.texts
    assert "$27.50 charged" in body[0]
    # The activity row, worded for a bank payment.
    rows = _notif(conn, 9014, "venue_payment_charged")
    assert [r["user_id"] for r in rows] == [9601]
    assert rows[0]["title"] == "Payment Cleared"
    assert "bank payment" in rows[0]["message"].lower()
    assert "has cleared" in rows[0]["message"]


def test_the_cleared_email_carries_the_review_ask(night):
    """The ask rides this email. When ACH settled silently, a gig whose
    debit cleared after the sweep's 7-day window was never asked about by
    either side."""
    import backend.payout_scheduler as ps
    conn = night(9015, 96150)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96150").fetchone()

    ps._send_venue_charged_email(conn, txn, 9701, via_ach=True)

    body = night.mails[0]["body"]
    # One "Rate Artist" link per slot row since 2026-11-21, each on its
    # own token; the act's name is already in the row beside it.
    assert body.count("Rate Artist") == 2, body[:400]
    assert "Fifty Proof" in body and "Fridays Past" in body
    assert body.count("/app/review.html?token=") == 2
    # Recorded, so the backstop sweep does not ask a second time.
    keys = sorted(r[0] for r in conn.execute(
        "SELECT notification_key FROM gig_email_log WHERE gig_id = 9015 "
        "AND notification_key LIKE 'venue_review_request%'"))
    assert keys == ["venue_review_request:9801", "venue_review_request:9802"]


# ── the debit STARTING ────────────────────────────────────────────────────
# Two tests here drove `_send_venue_ach_processing_email`: that the venue's
# "Bank payment started" notice also texted and logged, and that its text
# rode the `venue_payment_charged` preference rather than a switch of its
# own.
#
# 2026-11-21, the owner: *"venue got two emails, only need the final
# payment processed one... erase 1, so it doesn't send."* The email and the
# text are gone; `_record_ach_processing_activity` keeps the in-app row,
# which is what this now checks.
#
# Later the same day the row's WORDING changed too: it said the payment "has
# started" and that bank payments "take a few business days to clear", which
# answers when the artist is paid, not when the venue's own account is
# debited. The owner went looking for a $25 debit on his statement because of
# it. See `tests/test_one_event_one_notification.py` for the copy's own
# tests; this one only cares that the row still exists and mails nobody.
#
# Worth recording rather than just deleting: an ACH debit takes several
# business days, and the venue now gets no EMAIL in that gap. The activity
# row is the only thing standing in it.

def test_the_debit_starting_leaves_an_activity_row_and_mails_nobody(
        night, monkeypatch):
    """What survived the removal, and what must not come back.

    `create_notification` is recorded rather than read back out of the
    database: it writes through its own `SessionLocal`, which is not this
    test's connection, so the row would never appear in `conn` however
    correct the code is. The same shape as `_ensure_pair_messages_table`.
    """
    import backend.payout_scheduler as ps
    from backend.services import notification_service as _ns
    conn = night(9016, 96160)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 96160").fetchone()

    seen = []
    monkeypatch.setattr(
        _ns, "create_notification",
        lambda db, uid, ntype, title, message, **kw: seen.append(
            {"uid": uid, "type": ntype, "title": title, "message": message}))

    before = len(night.mails)
    ps._record_ach_processing_activity(conn, txn, 9701)

    assert len(night.mails) == before, (
        "the removed 'Bank payment started' email is sending again")
    assert seen, "the in-app row is gone too, leaving the ACH gap silent"

    # 2026-11-21, the owner, after checking his statement for a debit our own
    # notification had called already charged: *"change wording so venue user
    # knows its in process, funds removed from account in 2-4 days or
    # whatever"*. The title says PROCESS, and the body answers the question
    # the old "a few business days" never did -- when the VENUE's account is
    # debited, as opposed to when the artist gets paid.
    from backend.services import ach as _ach
    assert "in process" in seen[0]["title"].lower(), seen[0]
    msg = seen[0]["message"]
    assert "not left your account" in msg.lower(), msg
    # Pinned to the constant, not to the figure: the window is one edit away
    # (`ach.SETTLEMENT_WINDOW`) and this must not break when it moves.
    assert _ach.SETTLEMENT_WINDOW in msg, (msg, _ach.SETTLEMENT_WINDOW)


def test_pref_type_defaults_to_the_templates_own_key(fresh, fanout):
    """So every existing caller keeps the behavior it had."""
    db = _session(fresh)
    try:
        svc = ss.SmsService(db)
        assert svc.enabled
        # 9601 has a `venue_payment_charged` row and no other.
        assert svc.send_sms(user_id=9601, phone='615-555-0101', carrier='att',
                            notification_type='venue_payment_charged',
                            variables={'total_charged': '1.00'}) is True
        assert svc.send_sms(user_id=9601, phone='615-555-0101', carrier='att',
                            notification_type='venue_gig_booked',
                            variables={'artist_name': 'X'}) is False
        # ...and pref_type redirects which row decides, not which text is
        # sent. Driven with `venue_gig_booked`, which 9601 has NO
        # preference row for: it is refused on its own key above and
        # allowed here, which is the whole behavior. (It used to be driven
        # with `venue_ach_processing`, whose text was removed on
        # 2026-11-21 along with the email it accompanied.)
        redirected = svc.send_sms(
            user_id=9601, phone='615-555-0101', carrier='att',
            notification_type='venue_gig_booked',
            variables={'artist_name': 'X'},
            pref_type='venue_payment_charged')
        assert redirected is True, (
            "pref_type no longer redirects which preference row decides")
        assert "X" in fanout[-1]["body"], fanout[-1]["body"]
    finally:
        db.close()


# ── the webhook that settles it ──────────────────────────────────────────

def test_the_ach_settlement_webhook_calls_the_venue_notice():
    """Structural, because the webhook needs a signed Stripe event to drive
    end to end. Three things had to be true and none of them were: the
    handler calls the notice, passes `via_ach`, and re-reads the FULL
    transaction row -- its own SELECT projects a handful of columns and the
    notice needs the money ones."""
    src = pathlib.Path("backend/routes/stripe_connect.py").read_text()
    head, _, rest = src.partition('elif event_type == "payment_intent.succeeded":')
    assert rest, "handler not found"
    block = rest.partition('elif event_type == "payment_intent.payment_failed"')[0]
    assert "_send_venue_charged_email" in block
    assert "via_ach=True" in block
    assert "SELECT * FROM transactions WHERE id = ?" in block
