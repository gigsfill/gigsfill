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
import re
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


def test_a_free_trial_is_told_there_is_nothing_to_do(db):
    """Not "add a card, it won't be charged": on a trial the task is
    satisfied, so the copy must not ask for anything."""
    _set_mode(db, 19, suspended=True, mode=None)
    said = ob._venue_payments_description(db, 19, DEFAULT)
    assert "Nothing to do" in said
    assert "charges you nothing" in said
    assert "Artists will be paid from this card" not in said
    assert "Enter your Venue's credit card" not in said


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
    # `venue_tax_settings` is created by `tests/conftest.py` as of
    # 2026-12-02, so this local CREATE now collides ("table already
    # exists"). Removed rather than made IF NOT EXISTS: the local copy
    # had drifted -- no `NOT NULL UNIQUE` on `venue_id`, which
    # production and conftest both carry -- and a local copy of a schema
    # is correct exactly until the real one is tightened.
    db.execute(text("INSERT INTO users (id, first_name, last_name, email, "
                    "   password, is_admin) "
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


# ── a free trial bypasses the card; turning it off asks for one ───────────
#
# The owner's rule, 2026-11-15: "ideally, free trial bypasses card. then as
# soon as I turn free trial off, the venue user should get the popup
# checklist, with Payments as the one thing not done."

def _venue(db, venue_id=19, is_test=0, customer="", pm=""):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "   email, password, is_admin) "
                    "VALUES (47, 'A', 'B', 'o@e.com', 'x', 'false')"))
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, is_test, "
                    "   payment_status) VALUES (:v, 47, 'V', :t, 'active')"),
               {"v": venue_id, "t": is_test})
    db.execute(text("INSERT INTO entity_payment_settings (entity_type, entity_id, "
                    "   stripe_customer_id, stripe_payment_method_id) "
                    "VALUES ('venue', :v, :c, :p)"),
               {"v": venue_id, "c": customer, "p": pm})
    db.commit()


def test_a_free_trial_needs_no_card_and_a_self_pay_venue_does(db):
    """Self-pay is the trap here: GigsFill stays out of the gig money, but
    it still bills the venue monthly, and self_pay_billing charges
    stripe_payment_method_id to do it."""
    _venue(db)
    _set_mode(db, 19, suspended=True, mode=None)                 # free trial
    assert bm.card_required(db, 19) is False
    _set_mode(db, 19, suspended=True, mode="self_pay", history="self_pay")
    assert bm.card_required(db, 19) is True
    _set_mode(db, 19, suspended=False, mode=None)                # full service
    assert bm.card_required(db, 19) is True


def test_a_demo_venue_needs_no_card(db):
    _venue(db, is_test=1)
    _set_mode(db, 19, suspended=False, mode=None)
    assert bm.card_required(db, 19) is False


def test_card_required_falls_back_to_yes(db):
    """The safe direction: GigsFill can still collect what it is owed."""
    assert bm.card_required(db, 404) is True


def test_a_stripe_customer_is_not_a_card(db):
    """The regression this was found by. Stripe creates a customer the moment
    the Payments tab is opened, so the mandatory task read 'done' for a venue
    with no card — the Add Gig gate let them through and /payment-status then
    suspended them and hid their listings."""
    _venue(db, customer="cus_realbutuseless", pm="")
    _set_mode(db, 19, suspended=False, mode=None)
    assert ob._check_venue_mandatory(db, 19, "payments") is False


def test_a_payment_method_completes_the_task(db):
    """Card or verified bank — both land in stripe_payment_method_id."""
    _venue(db, customer="cus_x", pm="pm_x")
    _set_mode(db, 19, suspended=False, mode=None)
    assert ob._check_venue_mandatory(db, 19, "payments") is True


def test_the_payments_task_is_satisfied_while_a_trial_runs(db):
    """Not 'shown but unenforced' — satisfied, so nothing it gates blocks."""
    _venue(db, customer="", pm="")
    _set_mode(db, 19, suspended=True, mode=None)
    assert ob._check_venue_mandatory(db, 19, "payments") is True


def _checklist_tables(db):
    db.execute(text("CREATE TABLE IF NOT EXISTS onboarding_visits (id INTEGER "
                    "PRIMARY KEY AUTOINCREMENT, entity_type TEXT, entity_id INTEGER, "
                    "task_key TEXT, visited_at DATETIME)"))
    db.execute(text("CREATE TABLE IF NOT EXISTS venue_tax_settings (id INTEGER "
                    "PRIMARY KEY AUTOINCREMENT, venue_id INTEGER, require_w9 INTEGER, "
                    "updated_at DATETIME)"))
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "   email, password, is_admin) "
                    "VALUES (47, 'A', 'B', 'o@e.com', 'x', 'false')"))
    db.commit()


def test_turning_the_trial_off_leaves_payments_as_the_one_thing_not_done(db):
    """The owner's rule, as the checklist answers it. Everything else is
    finished during the trial; the card is the only thing left."""
    _venue(db, customer="cus_x", pm="")
    _checklist_tables(db)
    for key in ("email_notifications", "contract_settings", "pro_licensing",
                "edit_profile"):
        db.execute(text("INSERT INTO onboarding_visits (entity_type, entity_id, "
                        "   task_key, visited_at) VALUES ('venue', 19, :k, "
                        "   CURRENT_TIMESTAMP)"), {"k": key})
    db.execute(text("INSERT INTO venue_tax_settings (venue_id, require_w9, "
                    "   updated_at) VALUES (19, 0, CURRENT_TIMESTAMP)"))
    db.commit()
    user = types.SimpleNamespace(id=47, is_admin="false")

    _set_mode(db, 19, suspended=True, mode=None)                 # trial on
    out = ob.get_onboarding_checklist("venue", 19, user=user, db=db)
    assert out["all_complete"] is True, [t for t in out["tasks"] if not t["completed"]]

    _set_mode(db, 19, suspended=False, mode=None)                # trial off
    out = ob.get_onboarding_checklist("venue", 19, user=user, db=db)
    outstanding = [t["title"] for t in out["tasks"] if not t["completed"]]
    assert outstanding == ["Payments"], outstanding
    # all_complete False is what sets window._obNeedsSetup, which is what
    # pops the checklist and refuses to open the Add Gig modal.
    assert out["all_complete"] is False


# ── a no-card suspension must not outlive the requirement ─────────────────

def _suspend(db, venue_id, reason):
    db.execute(text("UPDATE venues SET payment_status = 'suspended', "
                    "   payment_suspended_at = '2026-11-15 00:00:00', "
                    "   payment_suspension_reason = :r WHERE id = :v"),
               {"r": reason, "v": venue_id})
    db.commit()


def _status(db, venue_id=19):
    return db.execute(text("SELECT payment_status FROM venues WHERE id = :v"),
                      {"v": venue_id}).scalar()


def test_a_no_card_suspension_is_lifted(db):
    """`payment_status='suspended'` hides a venue from public gig search and
    the open-gig digest, so a trial venue carrying one would owe nothing and
    still be invisible, with nothing on screen to explain it."""
    _venue(db)
    for reason in ("No payment card on file", "Payment card removed",
                   "Payment card removed with booked gigs"):
        _suspend(db, 19, reason)
        assert bm.clear_no_card_suspension(db, 19) is True, reason
        assert _status(db) == "active", reason


def test_a_finance_suspension_survives_a_trial(db):
    """A failed charge, unpaid platform fees and a chargeback are not
    'you have no card'. A trial must not wipe them."""
    _venue(db)
    for reason in ("Payment failed: card_declined",
                   "Self-pay platform fees unpaid: 4 attempts",
                   "Chargeback filed (dispute du_123)"):
        _suspend(db, 19, reason)
        assert bm.clear_no_card_suspension(db, 19) is False, reason
        assert _status(db) == "suspended", reason


def test_an_active_venue_is_left_alone(db):
    _venue(db)
    assert bm.clear_no_card_suspension(db, 19) is False
    assert _status(db) == "active"


def test_payment_status_does_not_suspend_a_free_trial(db):
    """Through the real endpoint: it is the thing that was doing the
    suspending, on any page load, before anyone had added a card."""
    from backend.routes.stripe_connect import get_venue_payment_status
    db.execute(text("CREATE TABLE IF NOT EXISTS gig_slots (id INTEGER PRIMARY KEY "
                    "AUTOINCREMENT, gig_id INTEGER, status TEXT, artist_id INTEGER)"))
    _venue(db)
    _checklist_tables(db)
    _set_mode(db, 19, suspended=True, mode=None)
    user = types.SimpleNamespace(id=47, is_admin="false")

    out = get_venue_payment_status(19, user=user, db=db)
    assert out["card_required"] is False
    assert out["has_card"] is False
    assert out["payment_status"] == "active"
    assert _status(db) == "active", "the endpoint suspended a free trial"

    # And it still suspends a venue that IS billed and has no card.
    _set_mode(db, 19, suspended=False, mode=None)
    out = get_venue_payment_status(19, user=user, db=db)
    assert out["card_required"] is True
    assert out["payment_status"] == "suspended"
    assert _status(db) == "suspended"


def test_payment_status_lifts_a_stale_no_card_suspension(db):
    """A venue suspended before the trial started must come back into
    search, not wait for someone to notice."""
    from backend.routes.stripe_connect import get_venue_payment_status
    db.execute(text("CREATE TABLE IF NOT EXISTS gig_slots (id INTEGER PRIMARY KEY "
                    "AUTOINCREMENT, gig_id INTEGER, status TEXT, artist_id INTEGER)"))
    _venue(db)
    _checklist_tables(db)
    _suspend(db, 19, "No payment card on file")
    _set_mode(db, 19, suspended=True, mode=None)

    out = get_venue_payment_status(19, user=types.SimpleNamespace(id=47), db=db)
    assert out["payment_status"] == "active"
    assert _status(db) == "active"


def test_the_card_gates_bypass_a_free_trial_in_the_browser():
    """Runs tests/js/free_trial_card_gates.js against the shipped guard and
    gate. Both have had this exact class of bug before."""
    import shutil
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT, "tests", "js", "free_trial_card_gates.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "all good" in res.stdout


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


# ── a venue preference that buys nothing is not offered ───────────────────
#
# The owner, 2026-11-16: "don't think this should be a preference since we
# now have the admin setting that venue's pay full fee. So, maybe this
# preference should be hidden or shown depending how admin sets the overall
# split of site?"

from backend.services import platform_fees as pf        # noqa: E402

TIERS = {"platform_fee_tiers": "1000:10,2500:7.5,0:5"}
ARTISTS_FREE = dict(TIERS, platform_fee_venue_percent="100",
                    platform_fee_artist_percent="0")
SPLIT_5050 = dict(TIERS, platform_fee_venue_percent="5",
                  platform_fee_artist_percent="5")


def test_no_artist_share_means_the_preference_buys_nothing():
    """The live setting. Artists pay 0%, so "cover the artist's share" has
    nothing to cover and its badge marks no difference."""
    assert pf.artist_pays_a_share(ARTISTS_FREE) is False
    assert pf.headline_rates(ARTISTS_FREE)["artist_rate_percent"] == 0


def test_an_artist_share_brings_the_preference_back():
    """Nothing is deleted — reinstate a share from Admin and the toggle and
    the badge mean something again."""
    assert pf.artist_pays_a_share(SPLIT_5050) is True


def test_it_reads_the_same_arithmetic_that_charges_the_fee():
    """Via headline_rates, not a second copy of the split maths — the way
    this went wrong before was a duplicate (see its docstring)."""
    for settings in (ARTISTS_FREE, SPLIT_5050):
        assert pf.artist_pays_a_share(settings) == (
            pf.headline_rates(settings)["artist_rate_percent"] > 0)


def test_artist_share_exists_fails_closed(db):
    """With the settings unreadable, the honest answer is not to advertise a
    distinction we cannot confirm. (The conftest fixture SEEDS
    platform_settings with the pre-2026-10-06 keys, where 'split' means
    50/50 and an artist share does exist — so the table is dropped here to
    reach the failure path rather than the default.)"""
    assert pf.artist_share_exists(db) is True, "fixture default is a 50/50 split"
    db.execute(text("DROP TABLE platform_settings"))
    db.commit()
    assert pf.artist_share_exists(db) is False


def test_the_badge_is_suppressed_while_artists_are_free(db):
    """Through the real query shape the artist's invitation list uses: the
    venue's stored election stays 1, and what the artist is TOLD is False."""
    db.execute(text("CREATE TABLE IF NOT EXISTS platform_settings ("
                    "   setting_key TEXT PRIMARY KEY, setting_value TEXT)"))
    for k, v in ARTISTS_FREE.items():
        db.execute(text("INSERT INTO platform_settings (setting_key, setting_value) "
                        "VALUES (:k, :v)"), {"k": k, "v": v})
    db.commit()
    assert pf.artist_share_exists(db) is False

    for k in ARTISTS_FREE:
        db.execute(text("DELETE FROM platform_settings WHERE setting_key = :k"), {"k": k})
    for k, v in SPLIT_5050.items():
        db.execute(text("INSERT INTO platform_settings (setting_key, setting_value) "
                        "VALUES (:k, :v)"), {"k": k, "v": v})
    db.commit()
    assert pf.artist_share_exists(db) is True


def test_the_row_ships_hidden_and_is_revealed_by_the_server_answer():
    """Default-hidden is the point: a JS error or a dead endpoint then hides
    a meaningless choice instead of offering one."""
    page = open(os.path.join(ROOT, "app", "venue-create-gigs.html")).read()
    row = page[page.index('id="venueAbsorbsFeeRow"'):][:220]
    assert "display: none" in row
    js = open(os.path.join(ROOT, "app", "static", "js",
                           "venue-create-gigs-init.js")).read()
    assert "_revealFeeAbsorptionIfArtistsPayAShare" in js
    # Revealed only on a number strictly greater than zero.
    assert "Number(data && data.artist_rate_percent) > 0" in js


def test_the_billing_endpoint_publishes_the_artist_rate():
    """The page cannot decide without it."""
    src = open(os.path.join(ROOT, "backend", "routes", "venues.py")).read()
    fn = src[src.index("def get_venue_billing_mode"):]
    fn = fn[:fn.index("@router.put")]
    assert '"artist_rate_percent": rates["artist_rate_percent"]' in fn


def test_the_email_center_empty_state_is_sized_where_it_is_used():
    """The Email Center lives embedded in venue-create-gigs.html, NOT in
    app/venue-email-center.html (CLAUDE.md says so). Its empty-state <svg>
    carries a viewBox and no width/height, so without these rules it falls
    back to the 300x150 default replaced-element box, stroked in
    currentColor: a venue with no preferred artists opened Send Email to a
    giant white graphic."""
    page = open(os.path.join(ROOT, "app", "venue-create-gigs.html")).read()
    assert ".empty-state svg" in page, \
        "the embedded Email Center has no empty-state icon sizing"
    rule = page[page.index(".empty-state svg"):][:160]
    assert "width: 56px" in rule and "height: 56px" in rule
    # And the markup that needs it is on this page, not only the orphan.
    js = open(os.path.join(ROOT, "app", "static", "js",
                           "venue-email-center.js")).read()
    assert 'class="empty-state"' in js


def test_the_invite_note_tells_artists_what_changes_and_where_to_get_help():
    """The owner's wording, 2026-11-16 and 2026-11-24. Copy, so asserted as
    copy — but on the things it must not lose.

    One note per booking process since 11-24: at a `venue_books` venue the
    acts do not book anything, so "auto-book" there would announce the
    wrong product to the whole room. Both must still name support, because
    an act who stalls on signup otherwise asks the venue.

    Which note actually reaches the box is behaviour, not text, and is
    pinned in tests/test_the_invite_note_matches_the_process.py.
    """
    js = open(os.path.join(ROOT, "app", "static", "js", "user-dropdown.js")).read()

    def _note(name):
        """The note as it will READ, not as it is typed.

        These are written as concatenated string literals, so a phrase can
        straddle a join -- "reach out to GigsFill " + "support, they can
        help you" -- and a substring test against the source would miss
        exactly the clause this test is here to protect.
        """
        out = js[js.index("var %s =" % name):]
        out = out[:out.index(";")]
        return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', out))

    artist_books = _note("INVITE_DEFAULT_NOTE_ARTIST_BOOKS")
    assert "auto-book" in artist_books
    assert "GigsFill support" in artist_books
    assert "grab the ones you want" not in artist_books, "superseded wording"

    venue_books = _note("INVITE_DEFAULT_NOTE_VENUE_BOOKS")
    assert "auto-book" not in venue_books, (
        "the hand-booking note promises auto-booking, which is the one "
        "thing that venue's acts cannot do")
    assert "fill in your availability" in venue_books
    assert "curate the calendar" in venue_books
    assert "GigsFill support" in venue_books

    mixed = _note("INVITE_DEFAULT_NOTE_MIXED")
    assert "auto-book" not in mixed and "curate" not in mixed, (
        "a note covering both processes claims one of them")
    assert "GigsFill support" in mixed

    # And the invite modal really consults the picker — a default nobody
    # sees is not a default.
    assert "_invApplyDefaultNote();" in js
    assert "INVITE_DEFAULT_NOTE;" not in js, (
        "a reference to the single pre-11-24 note survives")


def test_the_checklist_does_not_nag_the_page_it_sent_you_to():
    """Runs tests/js/onboarding_no_renag.js against the shipped file.

    The owner: "if getting to a page from the popup, don't let the popup
    happen again." The risk in obeying that is a dead button — the Add Gig
    and Book gates call showOnboardingChecklist() to explain why they
    refused — so the harness pins both directions.
    """
    import shutil
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT, "tests", "js", "onboarding_no_renag.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=60, cwd=str(ROOT))
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("clicking a task does not put the popup back",
                   "nor does a tab click while they are there",
                   "a gate that ASKS for it still opens it",
                   "a marker for another page does not silence this one"):
        assert needed in res.stdout, needed
