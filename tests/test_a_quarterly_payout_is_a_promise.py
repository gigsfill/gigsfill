"""A payout row is a promise, and a retry must not pay it twice.

`run_quarterly_affiliate_payouts` protects each transfer with
`idempotency_key=f"aff_payout_{payout_id}"`, and the endpoint's own audit
comment says that is what stops a double payout. It is not, in two
opposite directions:

* **Stripe expires an idempotency key after 24 hours.** A transfer that
  SUCCEEDED but whose response was lost leaves the row at
  `transfer_failed`, and the next quarterly run — or an admin pressing
  *Run payouts* — sends it again as a genuinely new transfer.
* **Within those 24 hours**, a retry that re-sums the earnings sends a
  DIFFERENT amount under the same key, which Stripe refuses outright
  (`Keys for idempotent requests can only be used with the same
  parameters they were first used with`). The row is parked at
  `transfer_failed` for ever.

The fix makes a payout row an immutable promise: `total_cents` plus
`snapshot_max_earning_id` say how much was promised and which earnings
that figure covers, and `transfer_group` is the durable handle that lets a
retry ask Stripe what it already holds. The one exception is a `no_stripe`
row, whose code path provably never called Stripe.

These tests patch `stripe.Transfer` on the REAL module rather than an
attribute of `backend.routes.affiliate`: there is no module-level
`import stripe` in that file — every use is a function-local import — so
patching the module attribute would catch nothing.
"""
import pytest
from sqlalchemy import text

import backend.routes.affiliate as aff


QUARTER_ROWS = None  # set per test by _setup


# ─── fixture plumbing ──────────────────────────────────────────────

def _setup(db, *, earnings, payout=None, connected=True, min_cents=5000):
    """Build the affiliate tables this path needs and seed one affiliate.

    `earnings` is a list of (id, cents, payout_id) — payout_id None means
    unpaid, which is what the SUM picks up.
    """
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS affiliate_earnings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_user_id INTEGER NOT NULL,
            venue_id INTEGER,
            earned_cents INTEGER NOT NULL DEFAULT 0,
            payout_id INTEGER
        )"""))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS affiliate_payouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_user_id INTEGER NOT NULL,
            quarter TEXT NOT NULL,
            total_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'processing',
            stripe_transfer_id TEXT,
            notes TEXT,
            paid_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            snapshot_max_earning_id INTEGER,
            UNIQUE(affiliate_user_id, quarter)
        )"""))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS entity_payment_settings (
            entity_type TEXT, entity_id INTEGER,
            affiliate_stripe_connect_account_id TEXT,
            affiliate_stripe_connect_onboarding_complete INTEGER DEFAULT 0
        )"""))

    for k, v in (("affiliate_enabled", "true"),
                 ("admin_stripe_secret_key", "sk_test_abc"),
                 ("affiliate_min_payout_cents", str(min_cents))):
        db.execute(text(
            "INSERT INTO platform_settings (setting_key, setting_value) VALUES (:k, :v)"
        ), {"k": k, "v": v})

    db.execute(text("""INSERT INTO users (id, first_name, last_name, email, password_hash)
                       VALUES (7, 'Ada', 'Byron', 'ada@example.com', 'x')"""))
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state)
                       VALUES (3, 7, 'The Room', 'Reno', 'NV')"""))
    if connected:
        db.execute(text("""
            INSERT INTO entity_payment_settings
                (entity_type, entity_id, affiliate_stripe_connect_account_id,
                 affiliate_stripe_connect_onboarding_complete)
            VALUES ('user', 7, 'acct_aff7', 1)"""))

    for eid, cents, pid in earnings:
        db.execute(text("""
            INSERT INTO affiliate_earnings (id, affiliate_user_id, venue_id, earned_cents, payout_id)
            VALUES (:i, 7, 3, :c, :p)"""), {"i": eid, "c": cents, "p": pid})

    if payout:
        db.execute(text("""
            INSERT INTO affiliate_payouts
                (id, affiliate_user_id, quarter, total_cents, status, snapshot_max_earning_id)
            VALUES (:i, 7, :q, :t, :s, :snap)"""),
            {"i": payout["id"], "q": aff._get_quarter(), "t": payout["total_cents"],
             "s": payout["status"], "snap": payout.get("snapshot_max_earning_id")})
    db.commit()


class _Stripe:
    """Records every create, and answers list() from a scripted state."""

    def __init__(self, existing=None, list_raises=False):
        self.created = []
        self.listed = []
        self._existing = existing or []
        self._list_raises = list_raises

    def create(self, **kw):
        self.created.append(kw)
        return type("T", (), {"id": f"tr_new_{len(self.created)}"})()

    def list(self, **kw):
        self.listed.append(kw)
        if self._list_raises:
            raise RuntimeError("stripe is unreachable")
        group = kw.get("transfer_group")
        return {"data": [t for t in self._existing if t.get("transfer_group") == group]}


@pytest.fixture
def stripe_stub(monkeypatch):
    import stripe

    def _install(existing=None, list_raises=False):
        st = _Stripe(existing=existing, list_raises=list_raises)
        monkeypatch.setattr(stripe.Transfer, "create", staticmethod(st.create))
        monkeypatch.setattr(stripe.Transfer, "list", staticmethod(st.list))
        return st

    return _install


@pytest.fixture(autouse=True)
def _no_mail(monkeypatch):
    """The quarterly email is a separate concern; capture its amount."""
    sent = []
    monkeypatch.setattr(
        aff, "_send_quarterly_affiliate_email",
        lambda db, uid, name, email, total_cents, rows, q, meets, mn, tid: sent.append(
            {"cents": total_cents, "transfer_id": tid}
        ),
    )
    return sent


def _row(db):
    return db.execute(text(
        "SELECT * FROM affiliate_payouts WHERE affiliate_user_id = 7"
    )).mappings().first()


def _linked(db):
    return [r["id"] for r in db.execute(text(
        "SELECT id FROM affiliate_earnings WHERE payout_id IS NOT NULL ORDER BY id"
    )).mappings().all()]


# ─── 1. the ordinary first run still works ─────────────────────────

def test_a_first_run_pays_the_sum_and_records_what_it_covers(db, stripe_stub):
    st = stripe_stub()
    _setup(db, earnings=[(1, 4000, None), (2, 3000, None)])

    aff.run_quarterly_affiliate_payouts(db)

    assert len(st.created) == 1, "the first run should send exactly one transfer"
    assert st.created[0]["amount"] == 7000
    assert st.created[0]["transfer_group"] == f"aff_payout_{_row(db)['id']}", \
        "transfer_group is the durable handle a retry looks the transfer up by; " \
        "without it an expired idempotency key leaves nothing to ask Stripe about"
    assert not st.listed, "a first run has nothing to verify — do not spend an API call"

    r = _row(db)
    assert r["status"] == "paid"
    assert r["total_cents"] == 7000
    assert r["snapshot_max_earning_id"] == 2, \
        "the row must record WHICH earnings its amount covers, or a retry " \
        "cannot send the same figure"
    assert _linked(db) == [1, 2]


# ─── 2. the double-pay this was written for ────────────────────────

def test_a_retry_adopts_a_transfer_stripe_already_holds(db, stripe_stub):
    """The 24-hour key has expired; Stripe still holds the transfer."""
    st = stripe_stub(existing=[
        {"id": "tr_already", "destination": "acct_aff7", "transfer_group": "aff_payout_9"}
    ])
    # The row promised 7000c and the send succeeded, but the response was
    # lost — so it reads `transfer_failed`. More has accrued since (id 3).
    _setup(db,
           earnings=[(1, 4000, None), (2, 3000, None), (3, 2500, None)],
           payout={"id": 9, "total_cents": 7000, "status": "transfer_failed",
                   "snapshot_max_earning_id": 2})

    aff.run_quarterly_affiliate_payouts(db)

    assert st.created == [], (
        "a second transfer for the same quarter is money out of the door that "
        "cannot be pulled back — the retry must adopt the existing one"
    )
    assert st.listed, "a retry must ASK Stripe before sending"

    r = _row(db)
    assert r["status"] == "paid", (
        "the adopted row must end up `paid`. Skipping the create by clearing "
        "`has_account` instead of using a flag drops into the else-branch and "
        "stamps `no_stripe` over the paid row"
    )
    assert r["stripe_transfer_id"] == "tr_already"
    assert _linked(db) == [1, 2], \
        "only the earnings the promised 7000c covers; id 3 accrued later and " \
        "rolls into next quarter"


def test_an_unanswerable_lookup_does_not_transfer(db, stripe_stub):
    st = stripe_stub(list_raises=True)
    _setup(db,
           earnings=[(1, 7000, None)],
           payout={"id": 9, "total_cents": 7000, "status": "transfer_failed",
                   "snapshot_max_earning_id": 1})

    aff.run_quarterly_affiliate_payouts(db)

    assert st.created == [], (
        "this is the one gate in the affiliate path that fails CLOSED: if we "
        "cannot establish whether a transfer exists, a late payout is an email "
        "and a duplicate is a loss"
    )
    r = _row(db)
    assert r["status"] == "transfer_failed", "the row stays put for a human"
    assert r["notes"] and "aff_payout_9" in r["notes"], \
        "the note must name the transfer_group so the operator can check Stripe"
    assert _linked(db) == [], "nothing was paid, so nothing may be marked paid"


# ─── 3. the hard stall, in the other direction ─────────────────────

def test_a_retry_sends_the_promised_amount_not_the_grown_sum(db, stripe_stub):
    """Stripe holds nothing, so this retry really does need to send."""
    st = stripe_stub(existing=[])
    _setup(db,
           earnings=[(1, 4000, None), (2, 3000, None), (3, 2500, None)],
           payout={"id": 9, "total_cents": 7000, "status": "transfer_failed",
                   "snapshot_max_earning_id": 2})

    aff.run_quarterly_affiliate_payouts(db)

    assert len(st.created) == 1
    assert st.created[0]["amount"] == 7000, (
        "earnings only grow, so re-summing sends a different amount under an "
        "idempotency key Stripe may already hold — which Stripe REFUSES, "
        "parking the row at transfer_failed for ever"
    )
    assert _linked(db) == [1, 2]


def test_a_processing_row_is_treated_as_possibly_sent(db, stripe_stub):
    """The process can die between the INSERT and reading the response."""
    st = stripe_stub(existing=[])
    _setup(db,
           earnings=[(1, 7000, None)],
           payout={"id": 9, "total_cents": 7000, "status": "processing",
                   "snapshot_max_earning_id": 1})

    aff.run_quarterly_affiliate_payouts(db)

    assert st.listed, (
        "`processing` means a create may have been issued and the answer lost; "
        "it is not 'nothing happened yet'"
    )


# ─── 4. the one legitimate refresh ─────────────────────────────────

def test_a_no_stripe_row_is_refreshed_once_the_affiliate_onboards(db, stripe_stub):
    """That branch provably never called Stripe, so the promise may grow."""
    st = stripe_stub(existing=[])
    _setup(db,
           earnings=[(1, 5000, None), (2, 4000, None)],
           payout={"id": 9, "total_cents": 5000, "status": "no_stripe",
                   "snapshot_max_earning_id": 1})

    aff.run_quarterly_affiliate_payouts(db)

    assert len(st.created) == 1
    assert st.created[0]["amount"] == 9000, (
        "a `no_stripe` row never reached Stripe, so its key is untouched and "
        "the affiliate is owed everything accrued — freezing it at the old "
        "figure would under-pay them for ever"
    )
    assert _linked(db) == [1, 2]
    assert not st.listed, "nothing was ever sent, so there is nothing to verify"


# ─── 5. the email must not contradict the money ────────────────────

def test_the_email_quotes_what_was_actually_sent(db, stripe_stub, _no_mail):
    stripe_stub(existing=[])
    _setup(db,
           earnings=[(1, 7000, None), (2, 2500, None)],
           payout={"id": 9, "total_cents": 7000, "status": "transfer_failed",
                   "snapshot_max_earning_id": 1})

    aff.run_quarterly_affiliate_payouts(db)

    assert _no_mail, "the quarterly email should still go out"
    assert _no_mail[-1]["cents"] == 7000, (
        "quoting this run's larger sum beside a smaller transfer is how an "
        "affiliate concludes they were short-paid"
    )


# ─── 6. the kill switch still wins ─────────────────────────────────

def test_a_disabled_program_sends_nothing(db, stripe_stub):
    st = stripe_stub()
    _setup(db, earnings=[(1, 9000, None)])
    db.execute(text("UPDATE platform_settings SET setting_value = 'false' "
                    "WHERE setting_key = 'affiliate_enabled'"))
    db.commit()

    aff.run_quarterly_affiliate_payouts(db)

    assert st.created == [] and _row(db) is None
