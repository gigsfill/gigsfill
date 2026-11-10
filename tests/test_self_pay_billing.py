"""Monthly billing for self-pay venues.

2026-11-10. Self-pay fees had accrued since the mode shipped with nothing
to bill them: `transactions` rows sitting at status='fee_accrued' forever.
This covers the sweep that turns them into one monthly invoice, the charge,
the retries, and what happens when a venue never pays.

The invariant everything here protects: a fee leaves 'fee_accrued' ONLY by
being attached to an invoice, and reaches 'paid' ONLY through one. That is
what makes the sweep safe to run twice.
"""
import datetime as dt

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.services import self_pay_billing as spb


# ── fixture ───────────────────────────────────────────────────────────────

SCHEMA = [
    """CREATE TABLE platform_settings (
        setting_key TEXT PRIMARY KEY, setting_value TEXT)""",
    """CREATE TABLE venues (
        id INTEGER PRIMARY KEY AUTOINCREMENT, venue_name TEXT, user_id INTEGER,
        payment_status TEXT DEFAULT 'active',
        payment_suspended_at DATETIME, payment_suspension_reason TEXT)""",
    """CREATE TABLE gigs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, venue_id INTEGER, date TEXT)""",
    """CREATE TABLE artists (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)""",
    """CREATE TABLE transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, gig_id INTEGER,
        amount_cents INTEGER DEFAULT 0, venue_charge_cents INTEGER DEFAULT 0,
        artist_id INTEGER,
        status TEXT, transaction_type TEXT, self_pay_invoice_id INTEGER,
        processed_at DATETIME, created_at DATETIME)""",
    """CREATE TABLE entity_payment_settings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT, entity_id INTEGER,
        stripe_customer_id TEXT, stripe_payment_method_id TEXT)""",
    """CREATE TABLE self_pay_invoices (
        id INTEGER PRIMARY KEY AUTOINCREMENT, venue_id INTEGER NOT NULL,
        period_start TEXT NOT NULL, period_end TEXT NOT NULL,
        fee_count INTEGER NOT NULL DEFAULT 0,
        amount_cents INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'open',
        attempts INTEGER NOT NULL DEFAULT 0, last_attempt_at DATETIME,
        failure_reason TEXT, stripe_payment_intent_id TEXT,
        created_at DATETIME, paid_at DATETIME, notes TEXT)""",
    """CREATE UNIQUE INDEX idx_spi_period
         ON self_pay_invoices(venue_id, period_start, period_end)""",
    """CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT, phone TEXT,
        sms_carrier TEXT)""",
    """CREATE TABLE entity_users (
        id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT,
        entity_id INTEGER, user_id INTEGER)""",
    """CREATE TABLE email_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT, template_key TEXT,
        subject TEXT, body TEXT)""",
]


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    s = sessionmaker(bind=engine)()
    for ddl in SCHEMA:
        s.execute(text(ddl))
    for k, v in (("self_pay_billing_enabled", "true"),
                 ("self_pay_billing_day", "1"),
                 ("self_pay_min_invoice", "10")):
        s.execute(text("INSERT INTO platform_settings VALUES (:k, :v)"),
                  {"k": k, "v": v})
    s.commit()
    return s


def mk_venue(db, name="The Mint", card=True, owner_email=None, extra_users=()):
    if owner_email or extra_users:
        db.execute(text("INSERT INTO users (email) VALUES (:e)"),
                   {"e": owner_email or "owner@example.com"})
        uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
        db.execute(text("INSERT INTO venues (venue_name, user_id) VALUES (:n, :u)"),
                   {"n": name, "u": uid})
    else:
        db.execute(text("INSERT INTO venues (venue_name) VALUES (:n)"), {"n": name})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    for addr in extra_users:
        db.execute(text("INSERT INTO users (email) VALUES (:e)"), {"e": addr})
        euid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
        db.execute(text("INSERT INTO entity_users (entity_type, entity_id, user_id) "
                        "VALUES ('venue', :v, :u)"), {"v": vid, "u": euid})
    if card:
        db.execute(
            text("""INSERT INTO entity_payment_settings
                      (entity_type, entity_id, stripe_customer_id, stripe_payment_method_id)
                    VALUES ('venue', :v, 'cus_test', 'pm_test')"""), {"v": vid})
    db.commit()
    return vid


def mk_fee(db, venue_id, cents, created_at, ttype="self_pay_fee",
           status="fee_accrued", gig_date="2026-10-18", artist="The Mint Trio"):
    db.execute(text("INSERT INTO gigs (venue_id, date) VALUES (:v, :d)"),
               {"v": venue_id, "d": gig_date})
    gid = db.execute(text("SELECT id FROM gigs ORDER BY id DESC LIMIT 1")).scalar()
    aid = None
    if artist:
        db.execute(text("INSERT INTO artists (name) VALUES (:n)"), {"n": artist})
        aid = db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(
        text("""INSERT INTO transactions
                  (gig_id, artist_id, venue_charge_cents, status, transaction_type, created_at)
                VALUES (:g, :a, :c, :s, :t, :at)"""),
        {"g": gid, "a": aid, "c": cents, "s": status, "t": ttype, "at": created_at})
    db.commit()


class FakeStripe:
    """Stands in for the stripe module. Records calls; fails on demand."""

    def __init__(self, fail=None, status="succeeded"):
        self.fail, self.status, self.calls = fail, status, []
        self.PaymentIntent = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise Exception(self.fail)
        return type("PI", (), {"id": f"pi_{len(self.calls)}", "status": self.status})()


NOV = dt.date(2026, 11, 1)   # billing day for October


# ── period maths ──────────────────────────────────────────────────────────

def test_the_period_billed_is_the_month_just_finished():
    assert spb.billing_period(dt.date(2026, 11, 1)) == (
        "2026-10-01", "2026-10-31", "2026-11-01")


def test_january_bills_december_of_the_previous_year():
    assert spb.billing_period(dt.date(2027, 1, 1)) == (
        "2026-12-01", "2026-12-31", "2027-01-01")


def test_february_length_is_not_assumed():
    assert spb.billing_period(dt.date(2028, 3, 1))[1] == "2028-02-29"  # leap


def test_the_billing_day_is_clamped_so_it_can_never_skip_february(db):
    db.execute(text("UPDATE platform_settings SET setting_value = '31' "
                    "WHERE setting_key = 'self_pay_billing_day'"))
    db.commit()
    assert spb.read_settings(db)["billing_day"] == 28


# ── what gets swept ───────────────────────────────────────────────────────

def test_an_accrued_fee_is_picked_up(db):
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-14 10:00:00")
    assert spb.accrued_fees(db, "2026-11-01") == {v: [{"txn_id": 1, "fee_cents": 500}]}


def test_only_self_pay_fees_are_swept(db):
    """A normal venue charge must never land on a self-pay invoice — that
    would bill the venue a second time for a gig Stripe already charged.

    The rows below carry status='fee_accrued' deliberately, which no real
    venue_charge would: it leaves transaction_type as the ONLY thing that
    can exclude them, so this test fails if that filter is ever dropped."""
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-14 10:00:00", ttype="venue_charge")
    mk_fee(db, v, 500, "2026-10-14 10:00:00", ttype="free_trial")
    mk_fee(db, v, 500, "2026-10-14 10:00:00", ttype="artist_payout")
    assert spb.accrued_fees(db, "2026-11-01") == {}


def test_a_self_pay_fee_that_is_not_accrued_is_left_alone(db):
    """Same trick the other way round: the type is right, so only the status
    filter stands between an already-billed fee and a second invoice."""
    v = mk_venue(db)
    for st in ("invoiced", "paid", "void"):
        mk_fee(db, v, 500, "2026-10-14 10:00:00", status=st)
    assert spb.accrued_fees(db, "2026-11-01") == {}


def test_a_fee_already_on_an_invoice_is_not_swept_again(db):
    """The status is left at 'fee_accrued' on purpose. A row that is both
    linked AND re-statused is excluded twice over and proves nothing; this
    one can only be excluded by the invoice link, which is the belt that
    holds if a charge crashes between linking and re-statusing."""
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-14 10:00:00")
    db.execute(text("UPDATE transactions SET self_pay_invoice_id = 1"))
    db.commit()
    assert spb.accrued_fees(db, "2026-11-01") == {}


def test_a_zero_fee_row_is_not_swept(db):
    """It would add nothing to the total but still count as a booking on the
    invoice line, and on its own it would build a $0 invoice for Stripe to
    reject. Free-trial rows are written with venue_charge_cents = 0."""
    v = mk_venue(db)
    mk_fee(db, v, 0, "2026-10-14 10:00:00")
    assert spb.accrued_fees(db, "2026-11-01") == {}


def test_a_fee_from_after_the_period_waits_for_its_own_month(db):
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-11-02 10:00:00")
    assert spb.accrued_fees(db, "2026-11-01") == {}


def test_a_booking_on_the_last_day_of_the_month_is_on_that_invoice(db):
    """The boundary that an exclusive end makes easy to get wrong."""
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-31 23:59:00")
    assert len(spb.accrued_fees(db, "2026-11-01")[v]) == 1


def test_the_period_end_is_exclusive_to_the_minute(db):
    """A fee stamped exactly at the boundary belongs to NOVEMBER. Pinning
    this is the difference between `created_at < end` and `<= end`, which
    is invisible with any other timestamp in the fixture."""
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-11-01")              # the boundary itself
    mk_fee(db, v, 500, "2026-11-01 00:00:00")     # and the first instant of it
    assert spb.accrued_fees(db, "2026-11-01") == {}


def test_two_venues_do_not_share_an_invoice(db):
    a, b = mk_venue(db, "A"), mk_venue(db, "B")
    mk_fee(db, a, 500, "2026-10-14 10:00:00")
    mk_fee(db, b, 700, "2026-10-14 10:00:00")
    got = spb.accrued_fees(db, "2026-11-01")
    assert sorted(got) == [a, b]
    assert got[a][0]["fee_cents"] == 500 and got[b][0]["fee_cents"] == 700


# ── building ──────────────────────────────────────────────────────────────

def test_an_invoice_is_built_and_its_fees_marked(db):
    v = mk_venue(db)
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    res = spb.build_invoices(db, today=NOV)
    assert res == [{"venue_id": v, "status": "invoiced", "invoice_id": 1,
                    "amount_cents": 2000, "fee_count": 4,
                    "period_start": "2026-10-01", "period_end": "2026-10-31"}]
    rows = db.execute(text("SELECT status, self_pay_invoice_id FROM transactions")).fetchall()
    assert all(r[0] == "invoiced" and r[1] == 1 for r in rows)


def test_a_period_under_the_minimum_rolls_forward_instead_of_billing(db):
    """$5 billed alone loses 8.9% to Stripe's fixed fee. It waits."""
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-14 10:00:00")
    res = spb.build_invoices(db, today=NOV)
    assert res[0]["status"] == "rolled_forward"
    assert db.execute(text("SELECT COUNT(*) FROM self_pay_invoices")).scalar() == 0
    assert db.execute(text("SELECT status FROM transactions")).scalar() == "fee_accrued"


def test_rolled_forward_fees_join_the_next_invoice(db):
    """The whole point of rolling forward: the money is not forgotten."""
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-14 10:00:00")          # October, under the min
    spb.build_invoices(db, today=NOV)
    mk_fee(db, v, 500, "2026-11-09 10:00:00")          # November
    mk_fee(db, v, 500, "2026-11-20 10:00:00")
    res = spb.build_invoices(db, today=dt.date(2026, 12, 1))
    assert res[0]["status"] == "invoiced"
    assert res[0]["amount_cents"] == 1500   # all three, October's included
    assert res[0]["fee_count"] == 3


def test_a_zero_minimum_bills_every_period(db):
    db.execute(text("UPDATE platform_settings SET setting_value = '0' "
                    "WHERE setting_key = 'self_pay_min_invoice'"))
    db.commit()
    v = mk_venue(db)
    mk_fee(db, v, 500, "2026-10-14 10:00:00")
    assert spb.build_invoices(db, today=NOV)[0]["status"] == "invoiced"


def test_running_the_sweep_twice_does_not_bill_the_month_twice(db):
    v = mk_venue(db)
    for _ in range(3):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    again = spb.build_invoices(db, today=NOV)
    assert again == []            # nothing left uninvoiced to sweep
    assert db.execute(text("SELECT COUNT(*) FROM self_pay_invoices")).scalar() == 1


def test_the_unique_index_is_the_real_guard_against_a_double_bill(db):
    """Belt and braces: even if the sweep logic were wrong, the schema says no."""
    v = mk_venue(db)
    db.execute(text("""INSERT INTO self_pay_invoices
            (venue_id, period_start, period_end, amount_cents)
            VALUES (:v, '2026-10-01', '2026-10-31', 1000)"""), {"v": v})
    db.commit()
    with pytest.raises(Exception):
        db.execute(text("""INSERT INTO self_pay_invoices
                (venue_id, period_start, period_end, amount_cents)
                VALUES (:v, '2026-10-01', '2026-10-31', 1000)"""), {"v": v})
        db.commit()


# ── charging ──────────────────────────────────────────────────────────────

def _one_open_invoice(db, cents=2000, n=4):
    v = mk_venue(db)
    for _ in range(n):
        mk_fee(db, v, cents // n, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    return v, spb.due_invoices(db)[0]


def test_a_successful_charge_marks_the_invoice_and_its_fees_paid(db):
    v, inv = _one_open_invoice(db)
    stripe = FakeStripe()
    ok, why = spb.charge_invoice(db, inv, stripe=stripe)
    assert (ok, why) == (True, "paid")
    row = db.execute(text("SELECT status, paid_at, stripe_payment_intent_id "
                          "FROM self_pay_invoices")).mappings().first()
    assert row["status"] == "paid" and row["paid_at"] and row["stripe_payment_intent_id"]
    assert {r[0] for r in db.execute(text("SELECT status FROM transactions")).fetchall()} == {"paid"}


def test_the_charge_is_for_the_fee_total_and_nothing_else(db):
    """The venue hands the artist their pay directly. If the gig amount ever
    reached Stripe here, a self-pay venue would be charged for the whole gig."""
    v, inv = _one_open_invoice(db, cents=2000, n=4)
    stripe = FakeStripe()
    spb.charge_invoice(db, inv, stripe=stripe)
    assert stripe.calls[0]["amount"] == 2000
    assert stripe.calls[0]["currency"] == "usd"
    assert stripe.calls[0]["off_session"] is True


def test_the_charge_is_labelled_on_the_venues_card_statement(db):
    """Otherwise the venue sees a bare "GIGSFILL" line for a charge covering
    a whole month of bookings and has nothing to reconcile it against."""
    v, inv = _one_open_invoice(db)
    stripe = FakeStripe()
    spb.charge_invoice(db, inv, stripe=stripe)
    assert stripe.calls[0]["statement_descriptor_suffix"] == "FEES OCT"


def test_no_card_on_file_is_a_failed_attempt_not_a_crash(db):
    v = mk_venue(db, card=False)
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    inv = spb.due_invoices(db)[0]
    ok, why = spb.charge_invoice(db, inv, stripe=FakeStripe())
    assert ok is False and "card" in why.lower()
    assert db.execute(text("SELECT attempts FROM self_pay_invoices")).scalar() == 1


def test_stripe_not_configured_fails_the_attempt_rather_than_the_process(db):
    v, inv = _one_open_invoice(db)
    ok, why = spb.charge_invoice(db, inv, stripe=None)
    assert ok is False and "Stripe" in why


def test_a_declined_card_is_retried_not_suspended_on_the_first_try(db):
    v, inv = _one_open_invoice(db)
    spb.charge_invoice(db, inv, stripe=FakeStripe(fail="card_declined"))
    row = db.execute(text("SELECT status, attempts FROM self_pay_invoices")).mappings().first()
    assert row["status"] == "open" and row["attempts"] == 1
    assert db.execute(text("SELECT payment_status FROM venues")).scalar() == "active"


def test_a_retry_waits_a_day(db):
    v, inv = _one_open_invoice(db)
    spb.charge_invoice(db, inv, stripe=FakeStripe(fail="card_declined"))
    assert spb.due_invoices(db) == []                       # not yet
    assert len(spb.due_invoices(db, now=spb._now_dt() + dt.timedelta(hours=25))) == 1


def test_running_out_of_attempts_suspends_the_venue(db):
    v, inv = _one_open_invoice(db)
    stripe = FakeStripe(fail="card_declined")
    for i in range(spb.MAX_ATTEMPTS):
        inv = db.execute(text("SELECT * FROM self_pay_invoices WHERE id = :i"),
                         {"i": inv["id"]}).mappings().first()
        spb.charge_invoice(db, inv, stripe=stripe)
    assert db.execute(text("SELECT status FROM self_pay_invoices")).scalar() == "failed"
    venue = db.execute(text("SELECT payment_status, payment_suspension_reason "
                            "FROM venues")).mappings().first()
    assert venue["payment_status"] == "suspended"
    assert venue["payment_suspension_reason"].startswith("Self-pay")


def test_paying_up_lifts_a_suspension_this_billing_caused(db):
    v, inv = _one_open_invoice(db)
    db.execute(text("""UPDATE venues SET payment_status='suspended',
                       payment_suspension_reason='Self-pay platform fees unpaid: x'"""))
    db.commit()
    spb.charge_invoice(db, inv, stripe=FakeStripe())
    assert db.execute(text("SELECT payment_status FROM venues")).scalar() == "active"


def test_paying_up_does_not_lift_a_suspension_from_a_failed_gig_charge(db):
    """Different problem, different fix. Clearing it here would put a venue
    with a dead card back in front of artists."""
    v, inv = _one_open_invoice(db)
    db.execute(text("""UPDATE venues SET payment_status='suspended',
                       payment_suspension_reason='Payment failed: card_declined'"""))
    db.commit()
    spb.charge_invoice(db, inv, stripe=FakeStripe())
    assert db.execute(text("SELECT payment_status FROM venues")).scalar() == "suspended"


def test_a_pending_payment_intent_is_not_treated_as_paid(db):
    v, inv = _one_open_invoice(db)
    ok, why = spb.charge_invoice(db, inv, stripe=FakeStripe(status="requires_action"))
    assert ok is False
    assert db.execute(text("SELECT status FROM transactions LIMIT 1")).scalar() == "invoiced"


def test_each_retry_gets_its_own_idempotency_key(db):
    """A reused key makes Stripe replay the cached decline, so the card is
    never actually re-tried — the bug the gig-charge path already hit."""
    v, inv = _one_open_invoice(db)
    stripe = FakeStripe(fail="card_declined")
    spb.charge_invoice(db, inv, stripe=stripe)
    inv2 = db.execute(text("SELECT * FROM self_pay_invoices")).mappings().first()
    spb.charge_invoice(db, inv2, stripe=stripe)
    keys = [c["idempotency_key"] for c in stripe.calls]
    assert len(set(keys)) == 2, keys


# ── voiding ───────────────────────────────────────────────────────────────

def test_voiding_returns_the_fees_to_the_backlog(db):
    v, inv = _one_open_invoice(db)
    ok, _ = spb.void_invoice(db, inv["id"], "venue disputed it")
    assert ok
    assert db.execute(text("SELECT status FROM self_pay_invoices")).scalar() == "void"
    assert {r[0] for r in db.execute(text("SELECT status FROM transactions")).fetchall()} == {"fee_accrued"}
    # ...and they are billable again next month.
    assert len(spb.accrued_fees(db, "2026-12-01")[v]) == 4


def test_a_paid_invoice_cannot_be_voided(db):
    v, inv = _one_open_invoice(db)
    spb.charge_invoice(db, inv, stripe=FakeStripe())
    ok, why = spb.void_invoice(db, inv["id"])
    assert ok is False and "refund" in why


# ── the job ───────────────────────────────────────────────────────────────

def test_the_job_does_nothing_on_a_day_that_is_not_the_billing_day(db):
    v = mk_venue(db)
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    out = spb.run_billing(db, today=dt.date(2026, 11, 17), stripe=FakeStripe())
    assert out["built"] == []
    assert db.execute(text("SELECT COUNT(*) FROM self_pay_invoices")).scalar() == 0


def test_the_job_still_retries_on_other_days(db):
    """A failed invoice must not wait until the first of next month."""
    v, inv = _one_open_invoice(db)
    spb.charge_invoice(db, inv, stripe=FakeStripe(fail="card_declined"))
    db.execute(text("UPDATE self_pay_invoices SET last_attempt_at = '2026-11-01 00:00:00'"))
    db.commit()
    out = spb.run_billing(db, today=dt.date(2026, 11, 17), stripe=FakeStripe())
    assert out["built"] == [] and len(out["charged"]) == 1
    assert db.execute(text("SELECT status FROM self_pay_invoices")).scalar() == "paid"


def test_the_disabled_switch_keeps_accruing_and_never_bills(db):
    db.execute(text("UPDATE platform_settings SET setting_value = 'false' "
                    "WHERE setting_key = 'self_pay_billing_enabled'"))
    db.commit()
    v = mk_venue(db)
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    out = spb.run_billing(db, today=NOV, stripe=FakeStripe())
    assert out["built"] == [] and out["charged"] == []
    assert db.execute(text("SELECT status FROM transactions LIMIT 1")).scalar() == "fee_accrued"


def test_force_bills_a_single_venue_on_any_day(db):
    """What the admin 'Bill now' button does."""
    a, b = mk_venue(db, "A"), mk_venue(db, "B")
    for _ in range(4):
        mk_fee(db, a, 500, "2026-10-14 10:00:00")
        mk_fee(db, b, 500, "2026-10-14 10:00:00")
    out = spb.run_billing(db, today=dt.date(2026, 11, 17), venue_id=a,
                          force=True, stripe=FakeStripe())
    assert [r["venue_id"] for r in out["built"]] == [a]
    assert db.execute(text("SELECT COUNT(*) FROM self_pay_invoices")).scalar() == 1


def test_the_whole_run_end_to_end(db):
    v = mk_venue(db)
    for _ in range(8):
        mk_fee(db, v, 1500, "2026-10-14 10:00:00")      # 8 x $15 = $120
    out = spb.run_billing(db, today=NOV, stripe=FakeStripe())
    assert out["built"][0]["amount_cents"] == 12000
    assert out["charged"][0]["ok"] is True
    assert db.execute(text("SELECT status FROM self_pay_invoices")).scalar() == "paid"
    assert db.execute(text("SELECT COUNT(*) FROM transactions "
                           "WHERE status='paid'")).scalar() == 8


# ── the reason it is monthly at all ───────────────────────────────────────

def test_batching_is_what_makes_the_fee_worth_collecting():
    """Not a behaviour test — the arithmetic that chose monthly billing, kept
    here so a future change to per-booking charging has to argue with it.

    Stripe: 2.9% + 30c per charge."""
    def net(amount_cents, charges):
        each = amount_cents / charges
        return sum(each - (each * 0.029 + 30) for _ in range(charges))

    # Eight $15 fees: one invoice vs eight charges.
    assert round(net(12000, 1) / 100, 2) == 116.22
    assert round(net(12000, 8) / 100, 2) == 114.12

    # And the case the minimum exists for: a single $5 fee loses 8.9%.
    lone = 500 - (500 * 0.029 + 30)
    assert round((500 - lone) / 500 * 100, 1) == 8.9


# ── what the venue is told ────────────────────────────────────────────────
#
# The transport is intercepted in every one of these. Nothing here is
# allowed to reach a real mailbox.

@pytest.fixture
def mail(db, monkeypatch):
    """Capture outgoing mail instead of sending it, and load the real
    templates so these assert against the copy that actually ships."""
    from backend.email_templates import TEMPLATES
    for key in ("self_pay_invoice_paid", "self_pay_invoice_failed"):
        db.execute(
            text("INSERT INTO email_templates (template_key, subject, body) "
                 "VALUES (:k, :s, :b)"),
            {"k": key, "s": TEMPLATES[key]["subject"], "b": TEMPLATES[key]["body"]})
    db.commit()

    sent = []

    def fake_send(cfg, to_email, subject, body, **kw):
        sent.append({"to": to_email, "subject": subject, "body": body})
        return True

    import backend.scheduler as sched
    monkeypatch.setattr(sched, "send_email", fake_send)
    return sent


def test_a_paid_invoice_sends_an_itemised_receipt(db, mail):
    """One email after the charge, listing every booking it covers. A venue
    charged one number for several gigs has to be able to check it against
    their own diary without logging in."""
    v = mk_venue(db, owner_email="owner@themint.la")
    mk_fee(db, v, 700, "2026-10-04 10:00:00", gig_date="2026-10-04", artist="Cannons")
    mk_fee(db, v, 700, "2026-10-18 10:00:00", gig_date="2026-10-18", artist="Driftwood")
    mk_fee(db, v, 700, "2026-10-25 10:00:00", gig_date="2026-10-25", artist="Hop & Vine Duo")
    spb.build_invoices(db, today=NOV)
    spb.charge_invoice(db, spb.due_invoices(db)[0], stripe=FakeStripe())

    assert len(mail) == 1
    assert mail[0]["to"] == "owner@themint.la"
    assert mail[0]["subject"] == "GigsFill fees for October 2026 — $21.00"
    body = mail[0]["body"]

    # every line, in gig-date order
    for date_text in ("Sun, Oct 04", "Sun, Oct 18", "Sun, Oct 25"):
        assert date_text in body, date_text
    assert body.index("Oct 04") < body.index("Oct 18") < body.index("Oct 25")
    for artist in ("Cannons", "Driftwood"):
        assert artist in body
    # ...with the ampersand escaped, not raw.
    assert "Hop &amp; Vine Duo" in body and "Hop & Vine Duo" not in body

    assert body.count("$7.00") == 3          # the per-gig fee, three times
    assert "3 bookings" in body and "$21.00" in body
    assert "GIGSFILL FEES OCT" in body       # how it reads on the statement

    # The reassurance that has to be in a billing email from the platform
    # their artists are booked through.
    assert "pay your artists directly" in body
    assert "Nothing here is artist pay" in body
    assert "{{" not in body, "an unrendered variable reached the venue"


def test_a_booking_with_no_artist_still_gets_a_line(db, mail):
    """A cancelled-then-rebooked slot can leave artist_id null. The line has
    to appear anyway, or the rows will not add up to the total."""
    v = mk_venue(db, owner_email="owner@themint.la")
    mk_fee(db, v, 700, "2026-10-04 10:00:00", artist=None)
    mk_fee(db, v, 700, "2026-10-05 10:00:00", artist="Cannons")
    spb.build_invoices(db, today=NOV)
    spb.charge_invoice(db, spb.due_invoices(db)[0], stripe=FakeStripe())
    body = mail[0]["body"]
    assert body.count("$7.00") == 2 and "2 bookings" in body


def test_everyone_on_the_venue_account_is_billed_to(db, mail):
    """A multi-user venue's billing contact is often not whoever signed up."""
    v = mk_venue(db, owner_email="owner@themint.la",
                 extra_users=("books@themint.la", "acct@themint.la"))
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    spb.charge_invoice(db, spb.due_invoices(db)[0], stripe=FakeStripe())
    assert sorted(m["to"] for m in mail) == [
        "acct@themint.la", "books@themint.la", "owner@themint.la"]


def test_a_declined_card_warns_with_the_attempt_count(db, mail):
    v = mk_venue(db, owner_email="owner@themint.la")
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    spb.charge_invoice(db, spb.due_invoices(db)[0],
                       stripe=FakeStripe(fail="Your card was declined."))
    assert len(mail) == 1
    assert mail[0]["subject"].startswith("Card declined")
    assert "attempt 1 of 3" in mail[0]["body"]
    assert "Your card was declined." in mail[0]["body"]
    assert "{{" not in mail[0]["body"]


def test_one_failure_template_covers_the_retry_and_the_suspension(db, mail):
    """Two templates meant two places to keep the same facts straight. One
    template with a flag means the retry and the final notice cannot drift
    apart -- and the retries must not read like the suspension."""
    v = mk_venue(db, owner_email="owner@themint.la")
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    stripe = FakeStripe(fail="declined")
    for _ in range(spb.MAX_ATTEMPTS):
        inv = db.execute(text("SELECT * FROM self_pay_invoices")).mappings().first()
        spb.charge_invoice(db, inv, stripe=stripe)

    assert len(mail) == 3
    first, second, final = (m["body"] for m in mail)

    # The retries say which attempt it is and say nothing about a pause.
    assert "attempt 1 of 3" in first and "paused" not in first
    assert "attempt 2 of 3" in second
    assert "Nothing has been deleted" not in first

    # The last one says what has and has not happened, or a venue reads a
    # pause as a deletion and their artists as cancelled.
    assert "has been paused" in final
    assert "Nothing has been deleted" in final
    assert "artists are unaffected" in final
    assert "attempt 3 of 3" not in final      # not a retry notice

    # ...and all three itemise, so the venue can see what the money was for.
    for body in (first, second, final):
        assert "4 bookings" in body and "$20.00" in body
        assert "{{" not in body and "{{#" not in body


def test_a_venue_with_no_users_does_not_break_the_charge(db, mail):
    """No email address is a reason to log, not to leave the money
    uncollected."""
    v = mk_venue(db)                      # no owner row at all
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    ok, _ = spb.charge_invoice(db, spb.due_invoices(db)[0], stripe=FakeStripe())
    assert ok is True
    assert mail == []
    assert db.execute(text("SELECT status FROM self_pay_invoices")).scalar() == "paid"


def test_a_broken_template_does_not_undo_a_successful_charge(db, mail):
    v = mk_venue(db, owner_email="owner@themint.la")
    for _ in range(4):
        mk_fee(db, v, 500, "2026-10-14 10:00:00")
    spb.build_invoices(db, today=NOV)
    db.execute(text("DELETE FROM email_templates"))
    db.commit()
    ok, _ = spb.charge_invoice(db, spb.due_invoices(db)[0], stripe=FakeStripe())
    assert ok is True
    assert db.execute(text("SELECT status FROM self_pay_invoices")).scalar() == "paid"


# ── the wiring that fails silently when it is wrong ───────────────────────

BILLING_KEYS = ("self_pay_billing_enabled", "self_pay_billing_day",
                "self_pay_min_invoice")


def test_the_billing_settings_are_in_both_admin_whitelists():
    """A key in only one list renders and appears to save, then is dropped
    on write or never loads back. Same guard test_ach.py uses."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "backend" / "routes" / "admin.py").read_text()
    get_idx = src.index('@router.get("/api/admin/payment-settings")')
    put_idx = src.index('@router.put("/api/admin/payment-settings")')
    get_block, put_block = src[get_idx:put_idx], src[put_idx:put_idx + 4000]
    for key in BILLING_KEYS:
        assert f"'{key}'" in get_block, f"GET payment_keys missing {key}"
        assert f"'{key}'" in put_block, f"PUT payment_keys missing {key}"


def test_the_billing_settings_are_wired_through_the_admin_js():
    """The other half of the same silent failure: an input the page never
    reads back, or never sends, looks exactly like one that works."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "admin-platform.js").read_text()
    html = (Path(__file__).resolve().parents[1] / "app" / "admin.html").read_text()
    for el in ("selfPayBillingEnabled", "selfPayBillingDay", "selfPayMinInvoice"):
        assert f'id="{el}"' in html, f"{el} is not on the page"
        assert js.count(el) >= 3, f"{el} is not read, written and saved in the JS"
    for key in BILLING_KEYS:
        assert f"payload.{key}" in js, f"{key} is never sent to the server"


def test_the_scheduler_actually_runs_the_billing_job():
    """The engine being correct is worth nothing if nothing calls it. This
    is the one link no unit test can cover, because it lives inside a
    `while True` loop in a background thread."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "backend" / "scheduler.py").read_text()
    loop = src[src.index("def _scheduler_loop"):]
    assert "self_pay_billing" in loop, "the scheduler loop never calls the billing job"
    assert "self_pay_billing_last_run" in loop, "the daily run is not stamped, so a restart re-runs it"
