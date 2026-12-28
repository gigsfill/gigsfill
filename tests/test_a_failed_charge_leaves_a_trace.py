"""A declined card left no trace in the Activity Center.

2026-11-18, the owner: *"failed charges...let's address this and fix it."*

The venue got two or three emails and nothing else. The Activity Center is
the one place a venue looks to find out what happened to its money, and the
event where that matters most — we could not take it — was the one event
missing from it.

**Two rows per charge, maximum, on the state TRANSITIONS rather than the
attempts.** `MAX_CHARGE_ATTEMPTS` is 3 and retries fire daily, so a row per
attempt is three near-identical entries for one event; attempt 2 is not
news, nothing changed and the venue was told yesterday. What is news: the
first failure (fix your card, we retry tomorrow) and giving up (we could
not collect, you are suspended, the artists have been told).

Deduped through `gig_email_log`'s `UNIQUE(gig_id, notification_key)`, which
is atomic and survives the venue deleting the row from its own feed — a
SELECT over `notifications` would do neither, and it has to hold across two
PROCESSES: the scheduler's daily retry and the API's
`payment_intent.payment_failed` webhook, which is the only place an ACH
return ever arrives.

Two things found while reading, both fixed here:

  * the artist-side row on permanent failure reached only acts with a
    `fully_signed` contract, while `_send_charge_failed_email` emails EVERY
    act (fixed earlier the same day — it used to email nobody). So the mail
    and the feed disagreed about who gets told.
  * the profile UI's "Payment Failed" toggle is `transfer_failed_venue`,
    whose template reads *"You were charged but the transfer to the artist
    failed"* — the artist's payout bouncing, not the card being declined.
    The decline itself has no preference at all, by design.
"""
import ast
import datetime as _dt
import os
import pathlib
import sqlite3

import pytest


@pytest.fixture(scope="module")
def fresh():
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-fail-")
    path = os.path.join(tmp, "fail.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    yield {"path": path, "Session": sessionmaker(bind=engine)}
    engine.dispose()


def _seed(path, gig_id, parent_id, attempts=0, two_acts=True):
    """A gig whose venue charge is about to fail."""
    d = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript(f"""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
        VALUES (9401, 'Vee', 'Nue',  'venue@fail.test', 'h'),
               (9402, 'Op',  'Ener', 'opener@fail.test', 'h'),
               (9403, 'Head','Liner','head@fail.test', 'h');
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
        VALUES (9501, 9401, 'The Test Room', 'Nashville', 'TN');
        INSERT OR IGNORE INTO artists (id, user_id, name, city, state)
        VALUES (9551, 9402, 'Fifty Proof',  'Nashville', 'TN'),
               (9552, 9403, 'Fridays Past', 'Nashville', 'TN');
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status,
                          title, is_multi_slot)
        VALUES ({gig_id}, 9501, '{d}', '19:00', '22:00', 0, 'booked', 'Live Music', 1);
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '19:00', '20:00', 10.00, 'booked', 9551);
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             charge_attempts)
        VALUES ({parent_id}, {gig_id}, NULL, 'venue_charge', 'scheduled',
                2500, 2750, 0, 250, {attempts});
    """)
    if two_acts:
        conn.execute(
            "INSERT INTO gig_slots (id, gig_id, slot_number, start_time, "
            "end_time, pay, status, artist_id) VALUES (?, ?, 2, '20:00', "
            "'22:00', 15.00, 'booked', 9552)", (gig_id * 10 + 2, gig_id))
    conn.commit()
    conn.row_factory = sqlite3.Row
    return conn


@pytest.fixture
def failing(fresh, monkeypatch):
    """A charge about to fail, with every outbound call intercepted."""
    import backend.db as bdb
    import backend.payout_scheduler as ps

    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])
    mails = []
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda settings, to, subject, body, **_kw: mails.append(
                            {"to": to, "subject": subject, "body": body}))
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: True)

    opened = []

    def _go(gig_id, parent_id, attempts=0, two_acts=True):
        opened.append(_seed(fresh["path"], gig_id, parent_id, attempts, two_acts))
        return opened[-1]

    _go.mails = mails
    yield _go
    for c in opened:
        c.close()


def _rows(conn, gig_id, ntype):
    return conn.execute(
        "SELECT user_id, title, message FROM notifications WHERE gig_id = ? "
        "AND notification_type = ? ORDER BY user_id", (gig_id, ntype)).fetchall()


def _fail(conn, parent_id, venue_id=9501, attempts=0,
          reason="Your card was declined."):
    import backend.payout_scheduler as ps
    txn = conn.execute("SELECT * FROM transactions WHERE id = ?",
                       (parent_id,)).fetchone()
    ps._handle_charge_failure(conn, txn, venue_id, attempts, reason, None)


# ── the first failure ────────────────────────────────────────────────────

def test_a_declined_card_now_reaches_the_activity_center(failing):
    conn = failing(9701, 97001)
    _fail(conn, 97001)

    rows = _rows(conn, 9701, "venue_payment_failed")
    assert [r["user_id"] for r in rows] == [9401]
    assert rows[0]["title"] == "Payment Failed"
    msg = rows[0]["message"]
    assert "$27.50" in msg
    assert "try again tomorrow" in msg
    # Both acts, so the venue sees who is waiting on it.
    assert "Fifty Proof and Fridays Past" in msg
    assert "get paid" in msg            # plural, two acts
    assert "Your card was declined." in msg


def test_one_act_reads_as_one_act(failing):
    conn = failing(9702, 97010, two_acts=False)
    _fail(conn, 97010)
    msg = _rows(conn, 9702, "venue_payment_failed")[0]["message"]
    assert "Fifty Proof gets paid" in msg


def test_the_retry_does_not_write_a_second_row(failing):
    """Attempt 2 is not news: nothing changed and the venue was told
    yesterday. Three rows for one declined card is the wall of
    near-duplicates."""
    conn = failing(9703, 97020)
    _fail(conn, 97020, attempts=0)
    _fail(conn, 97020, attempts=1)
    assert len(_rows(conn, 9703, "venue_payment_failed")) == 1


def test_the_claim_survives_the_venue_deleting_the_row(failing):
    """Why the dedup lives in `gig_email_log` and not in a SELECT over
    `notifications`: the venue can delete its own notifications."""
    conn = failing(9704, 97030)
    _fail(conn, 97030, attempts=0)
    conn.execute("DELETE FROM notifications WHERE gig_id = 9704")
    conn.commit()
    _fail(conn, 97030, attempts=1)
    assert _rows(conn, 9704, "venue_payment_failed") == []


def test_the_claim_is_atomic_rather_than_read_then_write(failing):
    """It is reached from two processes — the scheduler's retry and the
    API's webhook — so a SELECT-then-INSERT would race between them."""
    import backend.payout_scheduler as ps
    conn = failing(9705, 97040)
    assert ps._claim_once(conn, 9705, 9501, "probe") is True
    assert ps._claim_once(conn, 9705, 9501, "probe") is False
    # And a missing gig or venue is refused rather than crashing.
    assert ps._claim_once(conn, None, 9501, "probe") is False
    assert ps._claim_once(conn, 9705, None, "probe") is False


# ── giving up ────────────────────────────────────────────────────────────

def test_the_final_failure_says_suspended_not_retrying(failing):
    conn = failing(9706, 97050)
    _fail(conn, 97050, attempts=2)          # 2 + 1 == MAX_CHARGE_ATTEMPTS

    assert _rows(conn, 9706, "venue_payment_failed") == [], \
        "the retry wording would be wrong here"
    rows = _rows(conn, 9706, "venue_payment_suspended")
    assert [r["user_id"] for r in rows] == [9401]
    assert rows[0]["title"] == "Venue Suspended"
    msg = rows[0]["message"]
    assert "3 attempts" in msg
    assert "suspended" in msg
    assert "have been told" in msg          # plural, two acts
    assert "reactivate" in msg


def test_both_rows_can_exist_for_one_charge_but_only_one_each(failing):
    """The two are different events with different consequences, so the
    first failure and giving up both land — and neither repeats."""
    conn = failing(9707, 97060)
    _fail(conn, 97060, attempts=0)
    _fail(conn, 97060, attempts=1)
    _fail(conn, 97060, attempts=2)
    assert len(_rows(conn, 9707, "venue_payment_failed")) == 1
    assert len(_rows(conn, 9707, "venue_payment_suspended")) == 1


def test_the_venue_team_all_get_the_row(failing):
    conn = failing(9708, 97070)
    conn.execute("INSERT OR IGNORE INTO users (id, first_name, email, password) "
                 "VALUES (9404, 'Team', 'team@fail.test', 'h')")
    conn.execute("INSERT OR IGNORE INTO entity_users (user_id, entity_type, "
                 "entity_id) VALUES (9404, 'venue', 9501)")
    conn.commit()
    try:
        _fail(conn, 97070)
        assert [r["user_id"] for r in _rows(conn, 9708, "venue_payment_failed")] \
            == [9401, 9404]
    finally:
        conn.execute("DELETE FROM entity_users WHERE user_id = 9404")
        conn.commit()


# ── the artist side ──────────────────────────────────────────────────────

def test_every_act_is_told_not_only_the_ones_who_signed(failing):
    """It reached only acts with a `fully_signed` contract, while
    `_send_charge_failed_email` emails every act — so the mail and the feed
    disagreed about who gets told."""
    conn = failing(9709, 97080)
    _fail(conn, 97080, attempts=2)

    rows = conn.execute(
        "SELECT artist_id, message FROM notifications WHERE gig_id = 9709 "
        "AND notification_type = 'contract_charge_failed' ORDER BY artist_id"
    ).fetchall()
    assert [r["artist_id"] for r in rows] == [9551, 9552]
    # Neither signed, so both get the plainer wording.
    for r in rows:
        assert "booked on" in r["message"]
        assert "fully signed contract" not in r["message"]


def test_a_signed_contract_keeps_the_stronger_wording(failing):
    """For them the obligation is already in force."""
    conn = failing(9710, 97090)
    conn.execute(
        "INSERT INTO gig_contracts (gig_id, artist_id, venue_id, status, "
        "venue_contract_id, contract_type) "
        "VALUES (9710, 9551, 9501, 'fully_signed', 1, 'performance')")
    conn.commit()
    _fail(conn, 97090, attempts=2)

    byid = {r["artist_id"]: r["message"] for r in conn.execute(
        "SELECT artist_id, message FROM notifications WHERE gig_id = 9710 "
        "AND notification_type = 'contract_charge_failed'").fetchall()}
    assert "fully signed contract" in byid[9551]
    assert "fully signed contract" not in byid[9552]
    assert "booked on" in byid[9552]


def test_one_act_cannot_hold_two_slots_so_one_row_each_is_safe(failing):
    """The fan-out walks SLOTS, so it would notify an act twice if an act
    could sit in two of them. It cannot: `gig_slots` carries
    UNIQUE(gig_id, artist_id). Written down because that constraint is what
    makes the per-slot loop safe, and if it is ever relaxed this fan-out
    needs to dedupe by artist."""
    conn = failing(9711, 97100)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE gig_slots SET artist_id = 9551 WHERE gig_id = 9711")
    conn.rollback()


# ── the async path ───────────────────────────────────────────────────────

def test_the_async_failure_webhook_writes_the_same_row():
    """Structural: an ACH return arrives ONLY here, days later, so without
    this call a bounced bank payment left no trace at all."""
    src = pathlib.Path("backend/routes/stripe_connect.py").read_text()
    block = src.partition('elif event_type == "payment_intent.payment_failed":')[2]
    assert block, "handler not found"
    assert "_notify_venue_charge_failed" in block
    assert "SELECT * FROM transactions WHERE id = ?" in block
    # Not the final wording: this handler parks the row in `charge_retry`.
    assert "final=False" in block


def test_the_two_paths_cannot_each_write_a_copy(failing):
    """The scheduler and the webhook both reach the first-failure notice."""
    import backend.payout_scheduler as ps
    conn = failing(9712, 97110)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 97110").fetchone()

    ps._notify_venue_charge_failed(conn, txn, 9501, "Bank payment returned")
    _fail(conn, 97110, attempts=0)

    rows = _rows(conn, 9712, "venue_payment_failed")
    assert len(rows) == 1
    assert "Bank payment returned" in rows[0]["message"], \
        "the first claim wins, which is the webhook's"


# ── the mislabelled toggle ───────────────────────────────────────────────

def test_the_payment_failed_toggle_no_longer_claims_to_be_the_charge():
    """`transfer_failed_venue` governs the ARTIST PAYOUT failing — its
    template reads "You were charged but the transfer to the artist
    failed". It was labelled "When a charge to your card fails", which is a
    different event, and the one event with no preference at all: the
    decline and suspension emails are hardcoded and deliberately ungated,
    because you do not opt out of "we could not take your money"."""
    js = pathlib.Path("app/static/js/user-profile.js").read_text()
    row = [l for l in js.splitlines()
           if "'transfer_failed_venue'" in l and "title:" in l]
    assert len(row) == 1, row
    assert "charge to your card fails" not in row[0]
    assert "payout to the artist failed" in row[0]

    # And the template really is about the payout, not the charge.
    tmpl = pathlib.Path("backend/email_templates.py").read_text()
    body = tmpl.partition('"transfer_failed_venue"')[2].partition("\n    },")[0]
    assert "transfer to the artist failed" in body


def test_the_decline_emails_stay_ungated():
    """Deliberate, and the reason the toggle above cannot cover them. If
    either grows a preference check, the label has to change with it."""
    src = pathlib.Path("backend/payout_scheduler.py").read_text()
    for fn in ("_send_venue_payment_warning", "_send_venue_suspended_email"):
        body = src.partition(f"def {fn}(")[2].partition("\ndef ")[0]
        assert "_pref_enabled" not in body, fn
