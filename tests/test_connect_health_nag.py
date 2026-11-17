"""The Stripe payout-account reminder: what it says, and when it stops.

2026-11-17, forwarded by the owner with "Having problems with this" — a
weekly "Action needed: your GigsFill payout account" for an artist whose
Connect account had been incomplete since June and auto-suspended in July.

Two things were wrong with it, and neither was the link (that mints a
fresh AccountLink per click and works):

  1. **It never stopped.** A 7-day debounce is a debounce, not an end, so
     an account that was never going to be finished generated the same
     email every week for five months — roughly twenty of them.
  2. **It never said what Stripe wanted.** "Some additional information"
     reads the same whether it is two minutes of typing or a passport
     scan, and the keys were in the database the whole time.
"""
import json
import sqlite3

import pytest

from backend.services import connect_health as ch


# ── the sentence ──────────────────────────────────────────────────────────

def test_the_keys_become_a_sentence_an_artist_can_act_on():
    """The real shape, copied from the production row for this artist."""
    due = ["business_profile.mcc", "business_profile.url", "external_account",
           "individual.address.city", "individual.address.line1",
           "individual.dob.day", "individual.dob.year",
           "individual.ssn_last_4", "tos_acceptance.date"]
    out = ch._requirements_sentence(due)
    assert out.startswith("Stripe still needs ")
    assert "a bank account to pay out to" in out
    assert "the last 4 digits of your SSN" in out
    # Four address keys and two dob keys are two facts, not six.
    assert out.count("your address") == 1
    assert out.count("your date of birth") == 1
    assert "individual" not in out, "no raw Stripe keys in front of an artist"
    assert out.endswith(".")


def test_a_key_we_have_no_words_for_is_counted_not_printed():
    """A raw key in an English sentence is worse than saying nothing."""
    out = ch._requirements_sentence(
        ["external_account", "individual.verification.additional_document"])
    assert "additional_document" not in out
    assert "a few more details" in out
    assert out == ("Stripe still needs a bank account to pay out to and "
                   "a few more details.")


def test_nothing_recognised_at_all_yields_no_sentence():
    """So the caller can fall back to the generic line rather than send
    "Stripe still needs ." to a real person."""
    assert ch._requirements_sentence(["relationship.title"]) == ""
    assert ch._requirements_sentence([]) == ""
    assert ch._requirements_sentence(None) == ""


def test_a_long_list_stays_a_sentence():
    out = ch._requirements_sentence([
        "external_account", "individual.address.line1", "individual.dob.day",
        "individual.ssn_last_4", "individual.first_name", "individual.phone",
        "individual.email", "business_profile.mcc", "business_profile.url",
        "tos_acceptance.date"])
    assert out.count(",") <= ch._REQUIREMENT_MAX
    assert "a few more details" in out


# ── when it stops ─────────────────────────────────────────────────────────

class _Conn(sqlite3.Connection):
    """A connection that can also carry the test's outbox.

    `sqlite3.Connection` takes no attributes of its own, and the service
    under test wants a RAW connection (it is called from the scheduler,
    which has no SQLAlchemy session), so the outbox rides along here
    rather than in a global.
    """
    sent = None


@pytest.fixture
def conn(monkeypatch):
    c = sqlite3.connect(":memory:", factory=_Conn)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE connect_account_health (
        artist_id INTEGER PRIMARY KEY,
        stripe_connect_account_id TEXT NOT NULL,
        charges_enabled INTEGER, payouts_enabled INTEGER,
        details_submitted INTEGER, disabled_reason TEXT,
        currently_due_json TEXT, past_due_json TEXT, errors_json TEXT,
        requirements_count INTEGER DEFAULT 0, last_polled_at DATETIME,
        last_changed_at DATETIME, artist_emailed_at DATETIME,
        unhealthy_since DATETIME, admin_alerted_at DATETIME,
        auto_suspended_at DATETIME)""")
    c.execute("""CREATE TABLE artists (
        id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT)""")
    c.execute("""CREATE TABLE users (
        id INTEGER PRIMARY KEY, email TEXT)""")
    c.execute("""CREATE TABLE entity_users (
        id INTEGER PRIMARY KEY, entity_type TEXT, entity_id INTEGER,
        user_id INTEGER)""")
    # `_artist_recipients` lets any band member silence this one for
    # themselves, so the table has to be here or every send is swallowed by
    # its own try/except.
    c.execute("""CREATE TABLE email_preferences (
        user_id INTEGER, notification_type TEXT, enabled INTEGER)""")
    c.execute("INSERT INTO users (id, email) VALUES (3, 'jeff@example.com')")
    c.execute("INSERT INTO artists (id, user_id, name) "
              "VALUES (2, 3, 'Stage 5 Clinger')")
    due = json.dumps(["external_account", "individual.dob.day",
                      "tos_acceptance.date"])
    c.execute("""INSERT INTO connect_account_health
        (artist_id, stripe_connect_account_id, charges_enabled,
         payouts_enabled, details_submitted, disabled_reason,
         currently_due_json, past_due_json, requirements_count,
         unhealthy_since)
        VALUES (2, 'acct_x', 0, 0, 0, 'requirements.past_due', ?, ?, 6,
                '2026-06-22 18:35:37')""", (due, due))
    c.commit()

    sent = []
    monkeypatch.setattr(ch, "_get_or_create_onboarding_url_for_artist",
                        lambda *a, **k: "https://gigsfill.com/api/stripe/onboarding/tok")
    import backend.scheduler as sched
    monkeypatch.setattr(sched, "get_smtp_settings", lambda cur: {"host": "x"})
    monkeypatch.setattr(sched, "send_email",
                        lambda smtp, to, subj, body, **kw: (
                            sent.append((to, subj, body)) or True))
    c.sent = sent
    return c


UNHEALTHY = {"is_healthy": False}


def test_the_reminder_goes_out_and_names_what_stripe_wants(conn):
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY) is True
    to, subj, body = conn.sent[0]
    assert to == "jeff@example.com"
    assert subj == "Action needed: your GigsFill payout account"
    assert "Stripe still needs a bank account to pay out to" in body
    assert "your date of birth" in body
    assert "some additional information" not in body, (
        "the generic line is the fallback, not the message")


def test_it_stops_once_the_final_notice_has_gone_out(conn):
    """The whole bug: the 30-day escalation already told them payouts are
    paused. The twenty-first weekly repeat adds nothing, and an artist who
    tries to book is told at the booking itself."""
    conn.execute("UPDATE connect_account_health "
                 "SET auto_suspended_at = '2026-07-23 06:43:34' "
                 "WHERE artist_id = 2")
    conn.commit()
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY) is False
    assert conn.sent == []


def test_an_account_that_recovers_and_breaks_again_is_a_new_incident(conn):
    """`auto_suspended_at` is cleared the moment the account goes healthy
    (audit_one_account), so the stop above is self-healing rather than a
    permanent gag on that artist."""
    conn.execute("UPDATE connect_account_health "
                 "SET auto_suspended_at = NULL, artist_emailed_at = NULL "
                 "WHERE artist_id = 2")
    conn.commit()
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY) is True


def test_the_admin_resend_still_works_on_a_suspended_account(conn):
    """"The artist says they never got the email" has to keep working --
    it is the one case where a human asked for the repeat."""
    conn.execute("UPDATE connect_account_health "
                 "SET auto_suspended_at = '2026-07-23 06:43:34', "
                 "    artist_emailed_at = CURRENT_TIMESTAMP "
                 "WHERE artist_id = 2")
    conn.commit()
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY) is False
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY, force=True) is True


def test_the_admin_resend_passes_force(_unused=None):
    """The admin endpoint builds a MINIMAL snapshot and must pass force, or
    its button silently does nothing for exactly the accounts an admin is
    most likely to be asked about."""
    import pathlib
    src = pathlib.Path("backend/routes/admin.py").read_text()
    assert "_maybe_email_artist(conn, artist_id, snap, force=True)" in src


def test_a_forced_send_still_names_the_requirements(conn):
    """The admin snapshot carries no requirement keys, so the body has to
    fall back to the ones the last audit stored."""
    conn.execute("UPDATE connect_account_health "
                 "SET artist_emailed_at = CURRENT_TIMESTAMP WHERE artist_id = 2")
    conn.commit()
    assert ch._maybe_email_artist(
        conn, 2, {"artist_id": 2, "is_healthy": False}, force=True) is True
    assert "a bank account to pay out to" in conn.sent[0][2]


def test_a_healthy_account_is_never_emailed(conn):
    assert ch._maybe_email_artist(conn, 2, {"is_healthy": True}) is False
    assert conn.sent == []


def test_the_debounce_still_holds_inside_seven_days(conn):
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY) is True
    conn.sent.clear()
    assert ch._maybe_email_artist(conn, 2, UNHEALTHY) is False, (
        "a second send the same day is the pestering the debounce exists for")
