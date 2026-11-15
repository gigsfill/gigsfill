"""Handing a demo venue over to the real business it was built for.

2026-11-15. `tools/make_demo_venue.py` fabricates a venue's own room so an
owner can look at it instead of imagining it. Wolfe Canyon Taphouse said
yes, so the mockup had to become theirs — and that is the dangerous half:
everything invented to make the demo look lived-in becomes a claim about a
real business the moment `is_test` comes off.

Two things are pinned here.

**The demo builder must never run on a promoted venue.** It is idempotent
in the wrong direction: it posts invented nights, books placeholder acts
against a real business, and re-inserts the deliberately-fake Stripe ids.
With `is_test = 0` those open nights go into public gig search and into the
open-gig digest to real artists, so a real act can book a date the venue
never offered.

**A venue must be told the truth about its own card.** The setup checklist
is the first screen a new venue meets, and its Payments task read "Artists
will be paid from this card" for every venue. On self-pay the venue pays
the artist on the night and the card is only billed for the monthly booking
fee, so that sentence was backwards for the first real venue on the
platform.
"""
import os
import sqlite3
import subprocess
import sys
import types

import pytest
from sqlalchemy import text

from backend.routes import onboarding as ob
from backend.routes.venues import _billing_state
from backend.services import billing_mode as bm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── the arrangement a venue is on, right now ──────────────────────────────

def _set_mode(db, venue_id, suspended, mode, history=None):
    db.execute(text("DELETE FROM venue_payment_overrides WHERE venue_id = :v"),
               {"v": venue_id})
    db.execute(text(
        "INSERT INTO venue_payment_overrides (venue_id, payments_suspended, "
        "   billing_mode) VALUES (:v, :s, :m)"),
        {"v": venue_id, "s": 1 if suspended else 0, "m": mode})
    db.execute(text("DELETE FROM venue_billing_mode_history WHERE venue_id = :v"),
               {"v": venue_id})
    if history:
        db.execute(text(
            "INSERT INTO venue_billing_mode_history (venue_id, mode, changed_at) "
            "VALUES (:v, :m, '2020-01-01 00:00:00')"),
            {"v": venue_id, "m": history})
    db.commit()


def test_current_mode_reads_the_three_arrangements(db):
    _set_mode(db, 7, suspended=False, mode=None)
    assert bm.current_mode(db, 7) == bm.FULL_SERVICE

    _set_mode(db, 7, suspended=True, mode="self_pay", history="self_pay")
    assert bm.current_mode(db, 7) == bm.SELF_PAY

    # payments_suspended with no billing_mode is a free trial, not self-pay.
    _set_mode(db, 7, suspended=True, mode=None)
    assert bm.current_mode(db, 7) == bm.FREE_TRIAL


def test_a_venue_with_no_override_row_is_full_service(db):
    """The default, and the safe direction to be wrong in: it promises the
    artist a payout GigsFill would in fact make."""
    assert bm.current_mode(db, 999) == bm.FULL_SERVICE


def test_current_mode_agrees_with_the_billing_panel(db):
    """Two surfaces, one answer. `_billing_state` backs the Payments panel
    and `current_mode` backs the checklist; a venue reading one and then the
    other must not be told two different things about its own money."""
    for suspended, mode, history in (
            (False, None, None),
            (False, "full_service", "full_service"),
            (True, "self_pay", "self_pay"),
            (True, None, None),
    ):
        _set_mode(db, 7, suspended, mode, history)
        assert bm.current_mode(db, 7) == _billing_state(db, 7)[0], (suspended, mode)


# ── what the setup checklist tells a venue about its card ─────────────────

DEFAULT = ("Enter your Venue's credit card with Stripe. "
           "Artists will be paid from this card.")


def test_self_pay_is_not_told_its_artists_are_paid_from_the_card(db):
    _set_mode(db, 19, suspended=True, mode="self_pay", history="self_pay")
    said = ob._venue_payments_description(db, 19, DEFAULT)
    assert "Artists will be paid from this card" not in said
    assert "pay your artists directly" in said
    assert "monthly" in said
    # The card is still required — only the sentence changes.
    assert "credit card with Stripe" in said


def test_a_free_trial_is_told_nothing_is_charged(db):
    _set_mode(db, 19, suspended=True, mode=None)
    said = ob._venue_payments_description(db, 19, DEFAULT)
    assert "Nothing is charged" in said
    assert "Artists will be paid from this card" not in said


def test_full_service_keeps_the_original_wording(db):
    _set_mode(db, 19, suspended=False, mode=None)
    assert ob._venue_payments_description(db, 19, DEFAULT) == DEFAULT


def test_the_payments_task_is_mandatory_in_every_arrangement():
    """A self-pay venue still owes the monthly booking fee, and a free trial
    ends. Re-wording the task must never quietly make the card optional."""
    task = [t for t in ob.VENUE_TASKS if t["key"] == "payments"][0]
    assert task["mandatory"] is True


def test_the_checklist_endpoint_actually_substitutes_the_sentence(db):
    """Through the real endpoint, not the helper: the description is built
    from a module-level constant, and the substitution is one line away from
    being dropped."""
    db.execute(text("CREATE TABLE onboarding_visits (id INTEGER PRIMARY KEY "
                    "AUTOINCREMENT, entity_type TEXT, entity_id INTEGER, "
                    "task_key TEXT, visited_at DATETIME)"))
    db.execute(text("CREATE TABLE venue_tax_settings (id INTEGER PRIMARY KEY "
                    "AUTOINCREMENT, venue_id INTEGER, require_w9 INTEGER, "
                    "updated_at DATETIME)"))
    db.execute(text("INSERT INTO users (id, first_name, last_name, email, "
                    "   password_hash, is_admin) "
                    "VALUES (47, 'A', 'B', 'o@e.com', 'x', 'false')"))
    db.execute(text("INSERT INTO venues (id, user_id, venue_name) "
                    "VALUES (19, 47, 'Wolfe Canyon Taphouse')"))
    db.commit()
    _set_mode(db, 19, suspended=True, mode="self_pay", history="self_pay")

    user = types.SimpleNamespace(id=47, is_admin="false")
    out = ob.get_onboarding_checklist("venue", 19, user=user, db=db)
    pay = [t for t in out["tasks"] if t["key"] == "payments"][0]
    assert "pay your artists directly" in pay["description"]
    assert "Artists will be paid from this card" not in pay["description"]
    assert pay["mandatory"] is True


# ── the demo builder must refuse a venue that has been handed over ────────

def _tiny_db(path, is_test):
    """Just enough schema for make_demo_venue to resolve the venue and stop."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT, password TEXT, first_name TEXT, last_name TEXT,
            is_admin TEXT, email_verified INTEGER, created_at TEXT);
        CREATE TABLE venues (id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER, venue_name TEXT, is_test INTEGER DEFAULT 0,
            deleted_at TEXT, created_at TEXT);
        CREATE TABLE gigs (id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER, date TEXT, status TEXT);
        CREATE TABLE preferred_artists (id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER, artist_id INTEGER, status TEXT, created_at TEXT);
    """)
    conn.execute("INSERT INTO users (id, email, first_name, last_name, is_admin) "
                 "VALUES (47, 'wolfecanyon@demo.gigsfill.com', 'W', 'T', 'false')")
    conn.execute("INSERT INTO venues (id, user_id, venue_name, is_test) "
                 "VALUES (19, 47, 'Wolfe Canyon Taphouse', ?)", (is_test,))
    conn.commit()
    conn.close()


def _run_builder(path):
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{path}")
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "make_demo_venue.py"),
         "--venue", "wolfe", "--weeks", "4", "--booked", "0.5"],
        capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)


def test_the_demo_builder_refuses_a_promoted_venue(tmp_path):
    """The whole point: a re-run after the hand-over would publish invented
    nights to real artists."""
    path = tmp_path / "promoted.db"
    _tiny_db(str(path), is_test=0)

    res = _run_builder(str(path))
    assert res.returncode == 3, (res.returncode, res.stdout, res.stderr)
    assert "REFUSING" in res.stdout

    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM gigs").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM preferred_artists").fetchone()[0] == 0
    finally:
        conn.close()


def test_the_demo_builder_still_runs_on_a_demo_venue(tmp_path):
    """The guard must not have broken the tool it protects: on a venue that
    IS still a demo it gets past the check and starts building."""
    path = tmp_path / "demo.db"
    _tiny_db(str(path), is_test=1)

    res = _run_builder(str(path))
    # It will fail later on the columns this tiny schema does not have; what
    # matters is that it did NOT refuse and did not exit 3.
    assert res.returncode != 3, res.stdout
    assert "REFUSING" not in res.stdout


# ── and what the card panes say, in the shipped JS ────────────────────────

def test_the_card_copy_follows_the_billing_mode_in_the_browser():
    """Runs tests/js/card_charge_sentence.js against the shipped file.

    Needs only node — no jsdom — because the sentence is a function and the
    two DOM touches are stubbed. Three other places read it, so a source
    assertion here would not notice the wrong branch being returned.
    """
    import shutil
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT, "tests", "js", "card_charge_sentence.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "all good" in res.stdout


# ── the promotion tool itself ─────────────────────────────────────────────

def test_the_promotion_tool_is_dry_run_by_default():
    """It deletes a venue's whole calendar. The default must be to show."""
    src = open(os.path.join(ROOT, "tools", "promote_demo_venue.py")).read()
    assert 'ap.add_argument("--apply", action="store_true"' in src
    assert "DRY RUN" in src
    # The order matters: nothing may be written before the --apply check.
    assert src.index("DRY RUN") < src.index("print(\"\\n    applying:\")")
