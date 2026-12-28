"""
Auto-Payout Scheduler
Runs inside the FastAPI app as a background thread.

FLOW:
1. At booking: transaction created with status 'scheduled' (no charge)
2. Day after gig at 5pm: scheduler charges venue card, then transfers to artist
3. If charge fails: retry up to 3 times over 3 days, then suspend venue
"""

import threading
import logging
import time
from datetime import datetime, timedelta
from backend.utils import utcnow_naive
from zoneinfo import ZoneInfo
import sqlite3
from backend.services import statement_descriptor
from backend.services import ach
from backend.db import get_db_connection as _raw_db_conn, _IS_POSTGRES
from sqlalchemy import text as _sa_text
import os
from backend.services.email_dispatch import format_email_date
from backend.services.notification_service import format_time_12hr
from backend.services import notification_service as _nsvc


def _compute_slot_times_sqlite(conn, gig_id: int, artist_id=None) -> str:
    """Sqlite-conn equivalent of email_dispatch.compute_slot_times.
    Returns the artist's slot time when artist_id is given (multi-slot),
    or the gig's full slot summary / overall window otherwise."""
    try:
        rows = conn.execute(
            "SELECT start_time, end_time, artist_id FROM gig_slots "
            "WHERE gig_id = ? AND status = 'booked' ORDER BY slot_number ASC",
            (gig_id,)
        ).fetchall()
        if rows:
            if artist_id is not None:
                for r in rows:
                    if r["artist_id"] == artist_id:
                        return f"{format_time_12hr(r['start_time'])} - {format_time_12hr(r['end_time'])}"
            return " | ".join(
                f"{format_time_12hr(r['start_time'])} - {format_time_12hr(r['end_time'])}"
                for r in rows
            )
        g = conn.execute("SELECT start_time, end_time FROM gigs WHERE id = ?", (gig_id,)).fetchone()
        if g and g["start_time"]:
            if g["end_time"]:
                return f"{format_time_12hr(g['start_time'])} - {format_time_12hr(g['end_time'])}"
            return format_time_12hr(g["start_time"])
    except Exception:
        pass
    return ""
def _needs_pw():
    """Does the live transport need an SMTP password? See
    email_service.transport_needs_password -- False whenever the
    Zoho Mail HTTPS API is configured, which is production."""
    try:
        from backend.email_service import transport_needs_password
        return transport_needs_password()
    except Exception:
        return True

from backend.services import gig_pay as _gp

logger = logging.getLogger("gigsfill.payout_scheduler")

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "backend.db")
MAX_CHARGE_ATTEMPTS = 3


def get_platform_timezone():
    try:
        conn = _raw_db_conn()
        cursor = conn.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'platform_timezone'"
        )
        row = cursor.fetchone()
        conn.close()
        if row and row[0]:
            return ZoneInfo(row[0])
    except Exception as e:
        logger.error(f"Error reading timezone: {e}")
    return ZoneInfo("America/Los_Angeles")


def platform_today(tz=None, now=None):
    """Today's date in the PLATFORM's timezone, as 'YYYY-MM-DD'.

    Gig dates (`gigs.date`) are venue-local naive strings. SQLite's
    `date('now')` is UTC, which is 5-8 hours AHEAD of every US venue, so
    comparing a gig date against it is wrong for part of every single day:
    from about 4pm Pacific onward the UTC date has already rolled over to
    tomorrow. Anything asking "is this gig still in the future" must ask a
    real timezone, not UTC. Prefer `venue_today` when the rows all belong
    to one venue -- that venue's own clock is the right one -- and use this
    when they do not, or as its fallback. See the "three clocks" note in
    CLAUDE.md.

    `now` is injectable so the behavior can be pinned at every hour of the
    day rather than only at whatever time the suite happens to run -- the
    failure mode this exists to prevent is an 8-hour-a-night bug that a
    daytime test run never sees.
    """
    from datetime import datetime as _dt
    tz = tz or get_platform_timezone()
    if now is None:
        return _dt.now(tz).strftime("%Y-%m-%d")
    if now.tzinfo is None:
        from datetime import timezone as _tzm
        now = now.replace(tzinfo=_tzm.utc)
    return now.astimezone(tz).strftime("%Y-%m-%d")


def venue_today(conn, venue_id, tz=None, now=None):
    """Today's date in THIS VENUE's timezone, as 'YYYY-MM-DD'.

    `now` is injectable for the same reason `platform_today`'s is, and it
    was missing until 2026-11-20 -- which left the one thing this
    function exists for with no coverage at all. Every caller's tests
    pinned the ANSWER (`today=...`) instead of the clock, so
    `venue_today` itself was never executed by the suite and a mutant
    replacing it with `datetime.utcnow()` survived. That is CLAUDE.md's
    *"a vacuously-passing test is the same mistake inverted"*: the
    injection added to make the tests deterministic had removed the only
    thing under test.

    Every gig in `_warn_artists_on_upcoming_gigs` belongs to one venue, so
    the venue's own clock is the correct one -- the same reason the radius
    blast resolves its past-date guard per venue rather than platform-wide:
    *"a venue a few timezones over would otherwise be told its gig is
    yesterday's while it is still tonight's."*

    Read-only, straight off the raw connection, deliberately. The ORM
    helper `utils.get_venue_timezone_str` persists the derived zone back to
    the row and commits, and opening a `SessionLocal` inside this failure
    path is what caused the "database is locked" interleaving that silently
    swallowed the second artist's warning. The resolution ORDER is shared
    with that helper through `utils.venue_zone_name`, so the two readers
    cannot drift; only the write-back is skipped. The platform zone is the
    last resort.
    """
    name = None
    try:
        row = conn.execute("SELECT timezone, state FROM venues WHERE id = ?",
                           (venue_id,)).fetchone()
        if row:
            keys = row.keys()
            from backend.utils import venue_zone_name
            name = venue_zone_name(
                row["timezone"] if "timezone" in keys else None,
                row["state"] if "state" in keys else None)
    except Exception as err:
        logger.warning("venue %s timezone lookup failed: %s", venue_id, err)
    zone = None
    if name:
        try:
            zone = ZoneInfo(name)
        except Exception:
            zone = None
    return platform_today(zone or tz, now=now)


def get_payout_time():
    try:
        conn = _raw_db_conn()
        cursor = conn.execute(
            "SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('payment_processing_hour', 'payout_time')"
        )
        rows = {r[0]: r[1] for r in cursor.fetchall()}
        conn.close()
        if 'payment_processing_hour' in rows and rows['payment_processing_hour']:
            return int(rows['payment_processing_hour']), 0
        if 'payout_time' in rows and rows['payout_time']:
            parts = rows['payout_time'].strip().split(":")
            return int(parts[0]), int(parts[1])
    except Exception as e:
        logger.error(f"Error reading payout_time: {e}")
    return 17, 0


def is_free_trial_row(override_row):
    """Is this venue on a free trial (as opposed to self-pay)?

    `venue_payment_overrides.payments_suspended` means "do not move money
    for this venue's gigs", and TWO arrangements set it:

        payments_suspended=1, billing_mode NULL        -> free trial
        payments_suspended=1, billing_mode 'self_pay'  -> self-pay

    Only the free trial is decided by this row. Self-pay is decided per
    gig, by the arrangement in force when that gig ENDED -- see
    `governing_mode` and services/billing_mode.py.
    """
    if not override_row or not override_row["payments_suspended"]:
        return False
    try:
        mode = override_row["billing_mode"]
    except (KeyError, IndexError, TypeError):
        mode = None
    return (mode or "").strip().lower() != "self_pay"


def governing_mode(gig_id, venue_id):
    """'full_service' or 'self_pay' for this gig, as of when it ended.

    The owner's rule (2026-11-12): a venue may change who pays right up to
    the moment the gig finishes, and the site honours it; a change made
    afterwards does not reach back. This runs the day after the gig, so
    "the venue's mode now" is the wrong question -- it has to be the mode
    at the gig's end, which is what `mode_at` answers from the history.

    One short-lived session rather than a raw-SQL copy of the lookup: the
    rule is written once, in services/billing_mode.py.
    """
    # Opening the session is inside the try as well. It is the step most
    # likely to fail in a worker that has been up for days, and a failure
    # there used to propagate straight out of this function -- past the
    # fallback that exists precisely so it cannot.
    db = None
    try:
        from backend.db import SessionLocal
        from backend.services import billing_mode as bm
        db = SessionLocal()
        end = bm.gig_end_utc(db, gig_id)
        return bm.mode_at(db, venue_id, end or utcnow_naive())
    except Exception as err:
        # Never guess self-pay on an error: that would silently skip a
        # charge an artist is waiting on, and the venue would not know they
        # now owed it. Full service is the default and the recoverable
        # direction -- a charge made in error can be refunded; a gig that
        # nobody paid for is found out by the artist.
        logger.error(f"governing_mode failed for gig {gig_id}: {err}")
        return "full_service"
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def convert_to_self_pay(conn, txn_id, gig_id, venue_id, amount_cents):
    """This gig ended under self-pay. Bill the booking fee, move no money.

    The venue pays the artist directly, so the scheduled charge becomes the
    accrual a self-pay booking would have created at booking time: one
    `self_pay_fee` row holding the FEE ALONE, swept onto a monthly invoice
    by services/self_pay_billing.py. The artist_payout children go to
    'suspended' -- the status this codebase already uses for "no money
    moves for this" -- so nothing can transfer against a charge that never
    happened.
    """
    from backend.db import SessionLocal
    from backend.services import platform_fees as pf
    db = SessionLocal()
    try:
        settings = {r[0]: r[1] for r in db.execute(
            _sa_text("SELECT setting_key, setting_value FROM platform_settings")).fetchall()}
    finally:
        db.close()
    fee = pf.self_pay_fee_cents(amount_cents, settings)
    note = (f"Venue self-pay at gig end — venue pays artist directly; "
            f"platform fee ${fee / 100:.2f} accrued")
    conn.execute(
        "UPDATE transactions SET status = 'fee_accrued', transaction_type = 'self_pay_fee', "
        "venue_charge_cents = ?, commission_cents = ?, payment_method_type = 'self_pay', "
        "notes = COALESCE(notes || ' | ', '') || ? WHERE id = ?",
        (fee, fee, note, txn_id))
    conn.execute(
        "UPDATE transactions SET status = 'suspended', "
        "notes = COALESCE(notes || ' | ', '') || ? "
        "WHERE parent_transaction_id = ? AND transaction_type = 'artist_payout'",
        ("Venue self-pay at gig end — paid directly by the venue", txn_id))
    conn.commit()
    logger.info(f"Txn {txn_id}: gig {gig_id} ended under self-pay — "
                f"no charge, ${fee / 100:.2f} booking fee accrued")



def process_payouts_now():
    """Process all pending payouts: charge venue card, then transfer to artist.

    Audit fix (May 2026 part 8): `tz` was referenced at three sites inside
    this function (the three `_handle_charge_failure` calls) but never set —
    only scheduler_loop() defined it. Every charge failure (card declined,
    no card on file, any Stripe exception) hit `NameError: tz`, caught by
    the outer except at the end and logged as a generic warning. **Charge
    retries were silently broken in production.** Now defined locally so
    all three call sites resolve.
    """
    try:
        import stripe
        tz = get_platform_timezone()

        conn = _raw_db_conn()
        conn.row_factory = sqlite3.Row

        row = conn.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'admin_stripe_secret_key'"
        ).fetchone()
        has_stripe_key = row and row[0]
        if has_stripe_key:
            stripe.api_key = row[0]
            # 2026-08-08 audit fix (finding #3): the scheduler runs in
            # its own process (gigsfill-scheduler.service via
            # scheduler_main.py) that never imports backend.main, so
            # the SDK network-retry setting configured in main.py is
            # NOT active here. Without it, the SDK bails on the first
            # transient blip (TCP drop, timeout) and we take the
            # non-CardError branch below — which used to bump
            # charge_attempts and, on the next tick, charge the card
            # AGAIN with a fresh idempotency key. Setting
            # max_network_retries=2 lets the SDK replay under the same
            # idempotency key on network errors, so Stripe returns the
            # cached result if the original request actually reached it.
            # Timeout at 15s matches main.py.
            try:
                stripe.max_network_retries = 2
                stripe.default_http_client_timeout = 15
            except Exception:
                pass  # older SDKs — safe to skip

        # Test Mode removed (Jul 1 2026): every scheduled row is now
        # treated as live. `payments_enabled` still exists in
        # platform_settings for historical reasons but is no longer read.
        # `has_stripe_key` above is the real gate — no key → no charge.

        # Use UTC for payout comparison — scheduled_process_at stored as naive UTC
        now = utcnow_naive().strftime('%Y-%m-%d %H:%M:%S')

        # BUG FIX (Jul 2026 audit): reap orphaned 'processing' rows before we
        # look at new work. process_payouts_now atomically claims a row into
        # 'processing' and commits, THEN calls Stripe. If the process was
        # killed between the claim commit and the Stripe response commit,
        # the row was stuck at 'processing' forever — invisible to every
        # subsequent tick. Any 'processing' row older than 15 minutes has
        # definitely lost its worker; either the PI was created (transition
        # to 'charged') or it wasn't (revert to 'scheduled' so the next
        # cycle picks it up). That is safe because the idempotency key is
        # deterministic per (gig, txn, ATTEMPT) and this reaper does NOT
        # bump `charge_attempts` — so the retry reuses the key the lost
        # worker used and Stripe replays its cached response instead of
        # charging again. Bumping the counter here would mint a new key
        # and charge the card a second time.
        try:
            stale_processing = conn.execute("""
                SELECT id, gig_id FROM transactions
                WHERE status = 'processing'
                  AND transaction_type IN ('venue_charge','single')
                  AND datetime(COALESCE(processed_at, created_at)) <= datetime(?, '-15 minutes')
            """, (now,)).fetchall()
            for _sp in stale_processing:
                _sp_tid = _sp["id"]
                _idempo = f"gig_{_sp['gig_id']}_txn_{_sp_tid}_charge"
                _resolved = False
                if has_stripe_key:
                    try:
                        _pi_search = stripe.PaymentIntent.list(limit=1)
                        # Stripe idempotency keys aren't queryable via API;
                        # the simplest guardrail is to revert to 'scheduled'
                        # and let the next tick retry with the same key —
                        # Stripe returns the existing PI on replay so we
                        # don't double-charge.
                        _ = _pi_search
                    except Exception:
                        pass
                conn.execute(
                    "UPDATE transactions SET status = 'scheduled', notes = COALESCE(notes,'') || ' [reaped from processing]' WHERE id = ?",
                    (_sp_tid,)
                )
                logger.warning(f"[REAPER] reverted stuck 'processing' txn {_sp_tid} back to 'scheduled'")
                _resolved = True
                _ = _resolved
            conn.commit()
        except Exception as _reaper_err:
            logger.error(f"[REAPER] stale-processing reap failed: {_reaper_err}")

        # Fetch venue_charge rows due for processing (one per gig, covers all slots)
        # Also fetch legacy 'single' type rows for backwards compatibility
        pending = conn.execute("""
            SELECT t.id, t.gig_id, t.artist_id, t.amount_cents, t.venue_charge_cents,
                   t.artist_payout_cents, t.commission_cents, t.to_user_id, t.from_user_id,
                   t.status, t.stripe_payment_intent_id, COALESCE(t.charge_attempts, 0) as charge_attempts,
                   COALESCE(t.transaction_type, 'single') as transaction_type,
                   g.venue_id, g.date as gig_date
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            WHERE t.status IN ('scheduled', 'charge_retry')
              AND t.transaction_type IN ('venue_charge', 'single')
              AND t.scheduled_process_at <= ?
            ORDER BY t.scheduled_process_at ASC
        """, (now,)).fetchall()

        if not pending:
            logger.info(f"No pending payouts at {now}")
        else:
            logger.info(f"Processing {len(pending)} payouts...")

        for txn in pending:
            # ---- PER-TRANSACTION ISOLATION ----
            # Everything below runs inside this try, and the reason is the
            # 2026-11-18 `sqlite3.Row.get` crash: a defect on ONE venue's
            # row propagated out of this loop to the function-level handler
            # at the bottom of `process_payouts_now`, so the remaining
            # venues in `pending` were never processed at all. One bad row
            # stopped everybody's money for that hour.
            #
            # The row is deliberately LEFT at 'processing'. The reaper above
            # reverts anything stuck there for 15 minutes back to
            # 'scheduled', and because NEITHER this path NOR the reaper
            # bumps `charge_attempts`, the retry reuses the same
            # attempt-scoped idempotency key
            # (`gig_{g}_txn_{t}_charge_attempt_{n}`) and Stripe replays
            # rather than charges again. **Do not bump the attempt counter
            # here** -- that mints a new key, and if the exception landed
            # after a PaymentIntent had already succeeded the card is
            # charged twice. Reverting the status here instead would race
            # an in-flight PaymentIntent we cannot see the outcome of.
            #
            # This catches defects, NOT payment failures -- a declined card
            # is handled by `_handle_charge_failure` inside the body and
            # never reaches here.
            try:
                txn_id = txn["id"]
                venue_id = txn["venue_id"]
                attempts = txn["charge_attempts"] or 0

                # ---- ATOMIC CLAIM: mark 'processing' so concurrent runs can't double-charge ----
                claimed = conn.execute(
                    "UPDATE transactions SET status = 'processing' WHERE id = ? AND status = ?",
                    (txn_id, txn["status"])
                ).rowcount
                conn.commit()
                if claimed == 0:
                    logger.info(f"Txn {txn_id}: already claimed by another process — skipping")
                    continue

                # Check free trial FIRST — applies to both test and live modes
                free_trial_check = conn.execute(
                    "SELECT payments_suspended, billing_mode FROM venue_payment_overrides WHERE venue_id = ?",
                    (venue_id,)
                ).fetchone()
                if is_free_trial_row(free_trial_check):
                    logger.info(f"Txn {txn_id}: Venue {venue_id} on free trial — marking suspended, skipping charge")
                    conn.execute(
                        "UPDATE transactions SET status = 'suspended', notes = COALESCE(notes || ' | ', '') || 'Free trial venue — direct payment' WHERE id = ?",
                        (txn_id,)
                    )
                    conn.commit()
                    continue
                # Who was paying when this gig ENDED? Not who is paying now:
                # this runs the day after, and a venue that switched after the
                # show must not change what happened at it.
                if governing_mode(txn["gig_id"], venue_id) == "self_pay":
                    convert_to_self_pay(conn, txn_id, txn["gig_id"], venue_id,
                                        txn["amount_cents"])
                    continue

                # Auto-settle unfiled door deals at $0 receipts. If the venue
                # never POSTed to /api/gigs/{id}/slots/{sid}/settle, the slot
                # has settled_at=NULL and the booking-time amount is the
                # guarantee (per _create_booking_transaction's door anchor).
                # We stamp settled_at=now with door_receipts_cents=0 +
                # settled_pay_cents=guarantee so the audit trail captures
                # "guarantee only — no receipts filed" instead of an indefinite
                # NULL. The transaction amount is already the guarantee so no
                # money math changes here; this only closes the books.
                try:
                    _unsettled = conn.execute("""
                        SELECT id, guarantee_cents FROM gig_slots
                        WHERE gig_id = ?
                          AND deal_type = 'door'
                          AND status = 'booked'
                          AND settled_at IS NULL
                    """, (txn["gig_id"],)).fetchall()
                    for _row in _unsettled:
                        _g = int(_row["guarantee_cents"] or 0)
                        conn.execute("""
                            UPDATE gig_slots
                            SET door_receipts_cents = 0,
                                settled_pay_cents = ?,
                                settled_at = ?,
                                pay = ?
                            WHERE id = ?
                        """, (_g, utcnow_naive().strftime("%Y-%m-%d %H:%M:%S"), _g / 100.0, _row["id"]))
                    if _unsettled:
                        conn.commit()
                        logger.info(f"Txn {txn_id}: auto-settled {len(_unsettled)} unfiled door slot(s) at $0 receipts (guarantee-only payout)")
                except Exception as _settle_e:
                    logger.warning(f"Txn {txn_id}: auto-settle of unfiled door slots failed (non-fatal): {_settle_e}")

                # ---- Charge venue card ----
                if not has_stripe_key:
                    logger.error(f"Txn {txn_id}: No Stripe key configured — CANNOT PROCESS")
                    _send_admin_alert(conn, "No Stripe Key — Payments Cannot Process",
                        f"""<p>The payout scheduler tried to process <strong>Transaction #{txn_id}</strong> but no Stripe secret key is configured.</p>
                        <p><strong>{_get_gig_summary(conn, txn)}</strong></p>
                        <p>Go to Admin → Platform Settings → Payments and enter your Stripe secret key.</p>
                        <p>All scheduled payments are <strong>blocked</strong> until this is fixed.</p>""")
                    break  # Don't process any more — they'll all fail

                venue_settings = conn.execute("""
                    SELECT stripe_customer_id, stripe_payment_method_id
                    FROM entity_payment_settings
                    WHERE entity_type = 'venue' AND entity_id = ?
                """, (venue_id,)).fetchone()

                if not venue_settings or not venue_settings["stripe_payment_method_id"]:
                    _handle_charge_failure(conn, txn, venue_id, attempts, "No payment card on file", tz)
                    # Jul 2026 audit: admin no longer emailed on venue-side
                    # payment issues — this is between the venue and the
                    # artist. Venue is already notified by
                    # `_send_venue_payment_warning` inside `_handle_charge_failure`;
                    # artist is notified on final failure. `logger.error` inside
                    # `_handle_charge_failure` leaves a journalctl breadcrumb
                    # for post-hoc admin forensics.
                    continue

                # (Free trial check already done above)

                venue_charge = txn["venue_charge_cents"]
            
                # 2026-09-29: put the gig date + artist name on the venue's card
                # statement. Venues booking several artists a month previously saw
                # a row of identical "GigsFill.com" lines with nothing to
                # reconcile against. Best-effort: any failure here leaves the
                # suffix unset and Stripe falls back to the account default —
                # a labelling problem must never block a charge.
                _desc_kwargs = {}
                try:
                    _dg = conn.execute("SELECT date FROM gigs WHERE id = ?",
                                       (txn["gig_id"],)).fetchone()
                    _da = None
                    if txn["artist_id"]:
                        _da = conn.execute("SELECT name FROM artists WHERE id = ?",
                                           (txn["artist_id"],)).fetchone()
                    _suffix = statement_descriptor.for_gig_charge(
                        _dg["date"] if _dg else None,
                        _da["name"] if _da else None,
                    )
                    if _suffix:
                        _desc_kwargs["statement_descriptor_suffix"] = _suffix
                except Exception as _e:
                    logger.warning(f"Txn {txn_id}: statement descriptor skipped - {_e}")

                # Platform-side failures so far on this row, kept apart from
                # `attempts` (the venue's). See the except branch below.
                _platform_errs = 0
                try:
                    _pe_row = conn.execute(
                        "SELECT COALESCE(platform_error_attempts, 0) FROM "
                        "transactions WHERE id = ?", (txn_id,)).fetchone()
                    _platform_errs = int(_pe_row[0]) if _pe_row else 0
                except Exception:
                    # Column missing on an un-migrated database: 0 keeps the
                    # key shape stable rather than failing the charge.
                    _platform_errs = 0

                # `_pe{n}` so a PLATFORM-side failure also yields a fresh
                # key. Stripe caches a failed response under an idempotency
                # key for 24h (see the Refire note below), and a platform
                # error deliberately does NOT bump `attempts` -- so without
                # this second dimension the retry after the fix would replay
                # the cached error and the fix would look like it had not
                # worked.
                #
                # Built here rather than inline: a parenthesised multi-line
                # value inside the call below ends with `),`, and
                # `test_statement_descriptor.py` locates charge sites with a
                # non-greedy `PaymentIntent.create\((.*?)\n\s*\)` regex, so
                # an inner closing paren truncates its view of the call and
                # it reports a missing statement descriptor that is really
                # there.
                _idem_key = (f"gig_{txn['gig_id']}_txn_{txn_id}_charge"
                             f"_attempt_{attempts + 1}_pe{_platform_errs}")

                payment_intent_id = None
                try:
                    pi = stripe.PaymentIntent.create(
                        amount=venue_charge,
                        currency="usd",
                        customer=venue_settings["stripe_customer_id"],
                        payment_method=venue_settings["stripe_payment_method_id"],
                        # 2026-11-20: THE bug this was all found from. Omitting
                        # `payment_method_types` defaults the intent to
                        # card-only, so Venue Demo's attached bank account was
                        # refused every night: "The PaymentMethod provided
                        # (us_bank_account) is not allowed for this
                        # PaymentIntent." `ach.payment_method_types` is the same
                        # list the SetupIntent offers -- the rails a venue may
                        # set up are now the rails we can charge. Takes the raw
                        # connection; `ach.is_enabled` accepts either.
                        payment_method_types=ach.payment_method_types(conn),
                        off_session=True,
                        confirm=True,
                        # Audit fix (Jul 2026 full-site audit — M-H2): include the
                        # attempt counter in the idempotency key. Previous key was
                        # `gig_{gig_id}_txn_{txn_id}_charge` with no attempt suffix,
                        # so when Admin → Payments → Refire was hit within 24h Stripe
                        # replayed the cached CardError under the same key and the
                        # card was NOT re-charged. Admin saw "refired" but nothing
                        # moved. Attempt-scoped key means each retry is a fresh
                        # PaymentIntent write while still deduping true replays.
                        idempotency_key=_idem_key,
                        metadata={
                            "gig_id": str(txn["gig_id"]),
                            "transaction_id": str(txn_id),
                            "platform": "gigsfill"
                        },
                        description=f"GigsFill Gig #{txn['gig_id']} - performance fee",
                        **_desc_kwargs,
                    )
                    payment_intent_id = pi.id
                    logger.info(f"Txn {txn_id}: Venue charged ${venue_charge/100:.2f} (PI: {payment_intent_id})")

                except stripe.error.CardError as e:
                    # Jul 2026 audit: no admin email on card decline — it's
                    # a venue-owned issue. Venue is warned by
                    # `_send_venue_payment_warning` inside `_handle_charge_failure`;
                    # artist is notified on final failure. Journalctl gets a
                    # `logger.error` from within the helper for forensics.
                    reason = str(getattr(e, 'user_message', e))
                    _handle_charge_failure(conn, txn, venue_id, attempts, reason, tz)
                    continue
                except (stripe.error.APIConnectionError, stripe.error.RateLimitError,
                        stripe.error.APIError) as e:
                    # 2026-08-08 audit fix (finding #3): transient network /
                    # rate-limit / API errors can be raised AFTER Stripe
                    # accepted the request and charged the card (TCP drop
                    # mid-response). Do NOT bump charge_attempts — the
                    # idempotency key at line 297 is attempt-scoped, so a
                    # counter bump makes the next tick's retry use a
                    # DIFFERENT key and Stripe would charge the card a
                    # second time. Instead, leave the row's status/counter
                    # untouched (it stays 'processing'); the orphan-'processing'
                    # reaper up top will reclaim it on the next tick and the
                    # retry will use the SAME idempotency key, giving Stripe
                    # a chance to return the cached success response.
                    logger.warning(
                        f"[payout] Transient Stripe error on txn {txn_id} "
                        f"(attempt {attempts + 1}) — leaving row 'processing' for "
                        f"reaper reclaim under same idempotency key: {e}"
                    )
                    continue
                except (stripe.error.InvalidRequestError,
                        stripe.error.AuthenticationError,
                        stripe.error.PermissionError) as e:
                    # 2026-11-20: OUR fault, not the venue's. A bad parameter,
                    # a payment method type we failed to allow, a revoked API
                    # key -- none of it is fixable by the venue, so none of it
                    # may count toward suspending them.
                    #
                    # This is not hypothetical. Every PaymentIntent.create in
                    # this codebase omitted `payment_method_types`, Stripe
                    # defaults that to card-only, and a venue paying by bank
                    # was refused nightly with
                    # "The PaymentMethod provided (us_bank_account) is not
                    # allowed for this PaymentIntent." It landed in the generic
                    # handler below, bumped `charge_attempts`, and was two
                    # nightly retries from suspending that venue and telling
                    # its artists the payment had bounced.
                    #
                    # `charge_attempts` and the row status are untouched, so
                    # the ordinary retry picks it up next tick.
                    # `platform_error_attempts` bumps instead, which both
                    # records it and freshens the idempotency key.
                    reason = str(e)[:200]
                    logger.error(
                        f"[payout] PLATFORM-side Stripe error on txn {txn_id} "
                        f"(venue {venue_id}, not counted against the venue): "
                        f"{type(e).__name__}: {reason}"
                    )
                    try:
                        conn.execute(
                            "UPDATE transactions SET platform_error_attempts = "
                            "COALESCE(platform_error_attempts, 0) + 1, "
                            "charge_failure_reason = ? WHERE id = ?",
                            (reason, txn_id))
                        getattr(conn, "connection", conn).commit()
                    except Exception as _ue:
                        logger.warning(f"[payout] txn {txn_id}: could not record "
                                       f"platform error: {_ue}")
                    # The operator is the one who can fix this, so the operator
                    # is who gets told. `_send_admin_alert` mails the operator,
                    # which is why it is the one sender in this module exempt
                    # from the template rule.
                    try:
                        _send_admin_alert(
                            conn,
                            f"GigsFill: charge blocked by a PLATFORM error "
                            f"(txn {txn_id}, venue {venue_id})",
                            f"<p>A venue charge could not be attempted because "
                            f"Stripe rejected <strong>our</strong> request. The "
                            f"venue has NOT been charged, NOT been warned and "
                            f"NOT had a strike recorded against it.</p>"
                            f"<p><strong>{type(e).__name__}:</strong> "
                            f"{_esc(reason)}</p>"
                            f"<p>Transaction {txn_id}, venue {venue_id}, "
                            f"${venue_charge / 100:.2f}. It will retry on the "
                            f"next sweep once the cause is fixed.</p>")
                    except Exception as _ae:
                        logger.warning(f"[payout] txn {txn_id}: admin alert "
                                       f"failed: {_ae}")
                    continue
                except Exception as e:
                    # Non-CardError, non-network, non-platform exceptions (an
                    # unexpected shape, a bug in our own handling). These are
                    # unlikely to have half-committed a charge, so we take the
                    # retry path (bump attempts, fresh idempotency key next
                    # tick).
                    reason = str(e)[:200]
                    _handle_charge_failure(conn, txn, venue_id, attempts, reason, tz)
                    continue

                # The venue's settlement email and activity row used to be
                # sent HERE, unconditionally, the moment `PaymentIntent.create`
                # returned without raising -- which is before this code has
                # looked at whether the money actually moved.
                #
                # 2026-11-21, the owner: *"the activity center is showing
                # duplicates"*, with a screenshot of "Payment Charged -- your
                # card was charged $25.00" sitting beside "Payment Processing
                # -- your bank payment has started", 0.86s apart on one gig.
                #
                # Both were true to their own code path and the pair was
                # nonsense: an ACH debit comes back `processing`, so this call
                # told the venue its CARD had been charged (via_ach defaults
                # False) days before the debit cleared, and then the ACH branch
                # below correctly said the bank payment had only just started.
                # Worse than a duplicate notification: that email carries the
                # fee breakdown and the REVIEW ASK, so both went out against
                # money the platform had not yet received.
                #
                # Moved to the charged path below. The ACH settlement has its
                # own call in the `payment_intent.succeeded` webhook with
                # `via_ach=True`, which is where it belonged all along.

                # Retrieve charge_id for source_transaction (bypasses pending balance)
                # AND the real Stripe processing fee from the charge's balance_transaction.
                # Storing the actual fee makes the admin Accounting page 100% accurate
                # rather than using the 2.9% + $0.30 formula estimate (which truncates
                # rather than rounding the way Stripe does, e.g. $15 → $0.73 vs $0.74).
                charge_id = None
                real_stripe_fee_cents = 0
                try:
                    pi_obj = stripe.PaymentIntent.retrieve(
                        payment_intent_id,
                        expand=["latest_charge.balance_transaction"]
                    )
                    if pi_obj.latest_charge:
                        charge_id = pi_obj.latest_charge.id if hasattr(pi_obj.latest_charge, "id") else pi_obj.latest_charge
                        bt = getattr(pi_obj.latest_charge, "balance_transaction", None)
                        if bt and getattr(bt, "fee", None) is not None:
                            real_stripe_fee_cents = int(bt.fee)
                except Exception as ce:
                    logger.warning(f"Txn {txn_id}: Could not retrieve charge_id/fee: {ce}")

                # 2026-09-29 (ACH): a card charge is synchronous — if
                # PaymentIntent.create didn't raise, the money is secured and
                # 'charged' is true. An ACH debit is NOT: it comes back
                # `processing` and settles over 3-5 business days, and can still
                # return afterwards. Marking it 'charged' here would open the
                # payout gate and transfer money to the artist that we have not
                # actually received.
                #
                # So park an in-flight ACH in `charge_processing`, which is
                # deliberately outside the payout gate's allowed set. The child
                # payout rows stay 'scheduled' and nothing transfers. When the
                # `payment_intent.succeeded` webhook flips the parent to
                # 'charged', the existing hourly stalled-transfer sweep — which
                # already picks up 'scheduled' children under a 'charged' parent
                # — pays the artists. No extra scheduler needed.
                _pi_state = ach.classify_intent_status(getattr(pi, "status", None))
                _is_ach = ach.is_ach_intent(pi)

                if _pi_state == "processing":
                    conn.execute(
                        """UPDATE transactions SET status = ?,
                           stripe_payment_intent_id = ?, charge_attempts = ?,
                           credit_card_fee_cents = ?,
                           notes = COALESCE(notes || ' | ', '') || ?
                           WHERE id = ?""",
                        (ach.CHARGE_PROCESSING, payment_intent_id, attempts + 1,
                         real_stripe_fee_cents,
                         'ACH debit processing — artist payout held until settlement',
                         txn_id)
                    )
                    conn.commit()
                    logger.info(
                        f"Txn {txn_id}: ACH debit PROCESSING (PI: {payment_intent_id}) "
                        f"— parent parked in '{ach.CHARGE_PROCESSING}', artist payout "
                        f"held until payment_intent.succeeded"
                    )
                    # The venue's "Bank payment started" email used to go
                    # here. Removed 2026-11-21, the owner: *"venue got two
                    # emails, only need the final payment processed one...
                    # erase 1, so it doesn't send."*
                    #
                    # The settlement email that follows carries everything
                    # it said and more -- the per-act breakdown, the fee
                    # split and the review ask. The cost, stated because it
                    # is real: an ACH debit takes a few business days, and
                    # the venue now hears nothing in that gap. The activity
                    # row below is what remains of it in-app.
                    _record_ach_processing_activity(conn, txn, venue_id)
                    _notify_artists_payout_pending(conn, txn_id)
                    continue  # Do NOT transfer to artists yet.

                if _pi_state != "charged":
                    # Neither settled nor in flight — requires_action,
                    # requires_payment_method, canceled. An off-session charge
                    # that needs the customer back at the keyboard hasn't taken
                    # the money and the scheduler can't prompt them.
                    reason = f"PaymentIntent returned status '{getattr(pi, 'status', '?')}'"
                    logger.error(f"Txn {txn_id}: {reason} — treating as charge failure")
                    _handle_charge_failure(conn, txn, venue_id, attempts, reason, tz)
                    continue

                # Mark parent as charged. Persist the real Stripe fee if we got it
                # (0 is the legacy default; admin endpoint falls back to the formula
                # estimate when this column is 0, so unfetched rows still render).
                conn.execute(
                    """UPDATE transactions SET status = 'charged',
                       stripe_payment_intent_id = ?, charge_attempts = ?,
                       credit_card_fee_cents = ?
                       WHERE id = ?""",
                    (payment_intent_id, attempts + 1, real_stripe_fee_cents, txn_id)
                )
                conn.commit()
                if real_stripe_fee_cents:
                    logger.info(f"Txn {txn_id}: real Stripe fee ${real_stripe_fee_cents/100:.2f} captured from balance_transaction")

                # NOW the money has moved, and only now. A card settles
                # inline, so this is the card path's settlement -- the ACH
                # path `continue`d above and gets its own call from the
                # `payment_intent.succeeded` webhook. After the UPDATE rather
                # than before it, so an email saying "charged" cannot precede
                # the row that says so.
                _send_venue_charged_email(conn, txn, venue_id)

                # Get all artist_payout children for this gig (covers multi-slot and single)
                # Find children awaiting transfer.
                # FIX (May 2026): Accept BOTH 'scheduled' (initial state for newly-
                # created child rows) and 'pending_transfer' (legitimate retry case
                # where a previous transfer attempt was blocked, e.g., artist not
                # onboarded). Previously this only matched 'pending_transfer', but
                # since we changed children's initial status to 'scheduled', this
                # query needed to expand or post-charge transfers would never fire.
                payout_rows = conn.execute("""
                    SELECT t.id, t.gig_id, t.artist_id, t.amount_cents, t.venue_charge_cents,
                           t.artist_payout_cents, t.commission_cents, t.to_user_id, t.from_user_id,
                           t.status, g.venue_id, g.date as gig_date
                    FROM transactions t
                    JOIN gigs g ON t.gig_id = g.id
                    WHERE t.parent_transaction_id = ?
                      AND t.transaction_type = 'artist_payout'
                      AND t.status IN ('scheduled', 'pending_transfer')
                """, (txn_id,)).fetchall()

                # For legacy 'single' transactions, treat the row itself as the payout
                if txn["transaction_type"] == 'single':
                    payout_rows = [txn]

                _transfer_to_artists(conn, stripe, payout_rows, charge_id, venue_id, txn_id, venue_charge)
            except Exception as _txn_err:
                _isolate_txn_failure(conn, txn, _txn_err)
                continue

        # ---- RETRY TRANSFERS for previously charged but untransferred transactions ----
        # CRITICAL FIX (May 2026): the retry query previously matched on status alone,
        # which caught FRESHLY-CREATED artist_payout children (they're inserted with
        # status='pending_transfer' at booking time, before the venue is charged).
        # The next scheduler tick would then fire the artist transfer, paying the
        # artist BEFORE the venue had been charged — moving real money on the
        # wrong schedule. Add a join to the parent venue_charge to ensure we only
        # retry children whose parent has actually been charged. For legacy 'single'
        # rows, no parent — but those have a stripe_payment_intent_id set when
        # charged, so check for that.
        # BUG FIX (Jul 2026 audit): also catch artist_payout children stuck at
        # 'scheduled' when their parent venue_charge has already moved to
        # 'charged'. Previously, if _transfer_to_artists was interrupted
        # mid-loop (scheduler crash / restart), any children not yet reached
        # remained at 'scheduled' — and the pending-payouts query at line 124
        # only reprocesses venue_charge/single rows, so those artist_payouts
        # never got picked up again. Artists never got paid despite the
        # venue being charged.
        stalled = conn.execute("""
            SELECT t.id, t.gig_id, t.artist_id, t.amount_cents, t.venue_charge_cents,
                   t.artist_payout_cents, t.commission_cents, t.to_user_id, t.from_user_id,
                   t.status, t.stripe_payment_intent_id, t.parent_transaction_id,
                   COALESCE(t.transaction_type, 'single') as transaction_type,
                   g.venue_id
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            WHERE t.status IN ('pending_transfer', 'transfer_failed', 'scheduled')
              AND t.transaction_type IN ('artist_payout', 'single')
              AND (
                -- artist_payout child: parent must be in charged state (or further along).
                -- Also picks up 'scheduled' children when the parent is 'charged' —
                -- the Jul 2026 orphan-recovery case.
                (t.transaction_type = 'artist_payout'
                 AND EXISTS (
                   SELECT 1 FROM transactions p
                   WHERE p.id = t.parent_transaction_id
                     AND p.status IN ('charged', 'paid', 'transferred')
                 ))
                OR
                -- legacy 'single' row: must have a payment_intent_id (i.e., was charged).
                -- 'scheduled' single rows without a PI are new bookings; leave those
                -- for the main pending loop.
                (COALESCE(t.transaction_type, 'single') = 'single'
                 AND t.stripe_payment_intent_id IS NOT NULL
                 AND t.stripe_payment_intent_id != ''
                 AND t.status IN ('pending_transfer', 'transfer_failed'))
              )
            ORDER BY t.id ASC
        """).fetchall()

        if stalled:
            logger.info(f"Retrying {len(stalled)} stalled transfers...")

        for txn in stalled:
            txn_id = txn["id"]
            # CRITICAL FIX (May 13 2026): see _transfer_to_artists for the
            # full bug write-up. Use txn.artist_id directly — joining via
            # artists.user_id fans out to all artists owned by the same
            # user and routes the transfer to whichever one happens to
            # come back first from the DB.
            if txn["artist_id"]:
                artist_row = conn.execute("""
                    SELECT stripe_connect_account_id, stripe_connect_onboarding_complete
                    FROM entity_payment_settings
                    WHERE entity_type = 'artist' AND entity_id = ?
                """, (txn["artist_id"],)).fetchone()
            else:
                # Legacy fallback for very old rows without artist_id
                artist_row = conn.execute("""
                    SELECT eps.stripe_connect_account_id, eps.stripe_connect_onboarding_complete
                    FROM entity_payment_settings eps
                    JOIN artists a ON a.id = eps.entity_id AND eps.entity_type = 'artist'
                    WHERE a.user_id = ?
                """, (txn["to_user_id"],)).fetchone()

            if not artist_row or not artist_row["stripe_connect_account_id"]:
                continue  # No connect account at all

            # If DB shows incomplete, verify live with Stripe before giving up
            onboarding_ok = bool(artist_row["stripe_connect_onboarding_complete"])
            if not onboarding_ok:
                try:
                    acct = stripe.Account.retrieve(artist_row["stripe_connect_account_id"])
                    onboarding_ok = bool(acct.charges_enabled and acct.payouts_enabled)
                    if onboarding_ok:
                        conn.execute(
                            "UPDATE entity_payment_settings SET stripe_connect_onboarding_complete = 1 WHERE stripe_connect_account_id = ?",
                            (artist_row["stripe_connect_account_id"],)
                        )
                        conn.commit()
                except Exception:
                    pass

            if not onboarding_ok:
                continue  # Still not onboarded

            try:
                # PROD FIX (May 11 2026): set source_transaction on retry
                # transfers too. Without it, Stripe doesn't chain the
                # artist's funds to the venue charge — funds become
                # "available" in the artist's Connect immediately and
                # could be paid out to bank before the venue's card has
                # actually settled to our account (~3 business days). If
                # the charge were disputed in that window, we'd have to
                # eat the loss.
                # The retry path's txn is the artist_payout CHILD which
                # has no stripe_payment_intent_id directly — PIs live on
                # the parent venue_charge. Walk up via parent_transaction_id
                # to find the PI, then expand to the latest charge.
                retry_charge_id = None
                pi_id = txn["stripe_payment_intent_id"] if "stripe_payment_intent_id" in txn.keys() and txn["stripe_payment_intent_id"] else None
                if not pi_id:
                    try:
                        parent_row = conn.execute(
                            "SELECT stripe_payment_intent_id FROM transactions WHERE id = (SELECT parent_transaction_id FROM transactions WHERE id = ?)",
                            (txn_id,)
                        ).fetchone()
                        if parent_row and parent_row[0]:
                            pi_id = parent_row[0]
                    except Exception:
                        pass
                if pi_id:
                    try:
                        pi_obj = stripe.PaymentIntent.retrieve(pi_id, expand=["latest_charge"])
                        if pi_obj.latest_charge:
                            retry_charge_id = pi_obj.latest_charge.id if hasattr(pi_obj.latest_charge, "id") else pi_obj.latest_charge
                    except Exception as ce:
                        logger.warning(f"Txn {txn_id}: Retry — could not retrieve charge_id: {ce}")

                # sqlite3.Row doesn't have .get() — use bracket indexing.
                # All callers fetched txn from a SELECT that includes
                # artist_payout_cents, so this column always exists.
                if (txn["artist_payout_cents"] or 0) <= 0:
                    logger.error(f"Retry txn {txn_id}: artist_payout_cents={txn['artist_payout_cents']} — SKIPPING zero/negative transfer")
                    continue

                _rtail, _rmeta = _payout_context(conn, txn["gig_id"])
                retry_kwargs = dict(
                    amount=txn["artist_payout_cents"],
                    currency="usd",
                    destination=artist_row["stripe_connect_account_id"],
                    metadata={
                        "gig_id": str(txn["gig_id"]),
                        "transaction_id": str(txn_id),
                        "platform": "gigsfill",
                        **_rmeta,
                    },
                    description=f"GigsFill Gig #{txn['gig_id']} payout{_rtail}"
                )
                if retry_charge_id:
                    retry_kwargs["source_transaction"] = retry_charge_id

                # Audit fix (Jul 2026 full-site audit — M-C1): re-read
                # parent + child status IMMEDIATELY before Transfer.create.
                # The outer SELECT at line 402 loaded a snapshot. Between
                # snapshot time and here, a Stripe webhook or admin action
                # could have flipped:
                #   - parent (venue_charge) → 'payment_cancelled' via
                #     charge.refunded / dispute_lost webhook
                #   - this child → 'payment_cancelled' via the same path
                # Firing Transfer.create in either case moves funds to the
                # artist even though the platform just refunded the venue.
                # Platform eats the whole payout. Skip on any status drift.
                _cur_child = conn.execute(
                    "SELECT status, parent_transaction_id FROM transactions WHERE id = ?",
                    (txn_id,)
                ).fetchone()
                if not _cur_child or (_cur_child["status"] or "") not in (
                    "pending_transfer", "transfer_failed", "scheduled"
                ):
                    logger.info(
                        f"Txn {txn_id}: retry re-check found child status="
                        f"'{_cur_child['status'] if _cur_child else 'MISSING'}' "
                        f"— skipping Transfer.create (state changed since sweep)"
                    )
                    continue
                _pid = _cur_child["parent_transaction_id"]
                if _pid:
                    _cur_parent = conn.execute(
                        "SELECT status FROM transactions WHERE id = ?",
                        (_pid,)
                    ).fetchone()
                    _pstatus = (_cur_parent["status"] if _cur_parent else "") or ""
                    if _pstatus not in ("charged", "paid", "transferred"):
                        logger.error(
                            f"Txn {txn_id}: retry re-check found parent status="
                            f"'{_pstatus}' (needed charged/paid/transferred) "
                            f"— refusing Transfer.create; money would flow "
                            f"to artist after platform refunded venue"
                        )
                        _send_admin_alert(conn,
                            f"⚠️ Retry Blocked — Parent Refunded (Txn #{txn_id})",
                            f"""<p><strong>{_get_gig_summary(conn, txn)}</strong></p>
                            <p>Retry-transfer sweep re-read the parent
                            venue_charge and found status
                            <code>{_pstatus}</code>. Transfer.create was
                            aborted before firing to prevent paying the
                            artist on a refunded charge.</p>
                            <p>Child transaction status:
                            <code>{_cur_child['status']}</code>. If this is
                            expected (e.g. cancellation still processing),
                            no action needed. If not, investigate the
                            parent flip.</p>""")
                        # Also mark this child as 'payment_cancelled' to
                        # match what the webhook path would have done, so
                        # future sweeps don't re-attempt.
                        try:
                            conn.execute(
                                "UPDATE transactions SET status = 'payment_cancelled', "
                                "notes = COALESCE(notes || ' | ', '') || ? "
                                "WHERE id = ? AND status IN ('pending_transfer','transfer_failed','scheduled')",
                                (f"Auto-cancelled by retry sweep — parent status was {_pstatus}", txn_id)
                            )
                            conn.commit()
                        except Exception as _cle:
                            logger.warning(f"Txn {txn_id}: post-block cleanup UPDATE failed: {_cle}")
                        continue
                else:
                    # Legacy 'single' row — no parent to check. Verify it still
                    # has a stripe_payment_intent_id (i.e., was charged) and
                    # status is still eligible.
                    if not pi_id:
                        logger.info(
                            f"Txn {txn_id}: legacy single row lost its PI reference "
                            f"between sweep and Transfer.create — skipping"
                        )
                        continue

                # Same idempotency key as the original payout attempt — if
                # the prior transfer actually succeeded but our DB wasn't
                # updated (e.g., process killed between Stripe ack and
                # SQL commit), Stripe returns the existing transfer
                # instead of creating a duplicate.
                transfer = stripe.Transfer.create(
                    idempotency_key=f"payout_{txn_id}_transfer",
                    **retry_kwargs,
                )
                conn.execute(
                    "UPDATE transactions SET status = 'transferred', stripe_transfer_id = ?, processed_at = ?, notes = ? WHERE id = ?",
                    (transfer.id, utcnow_naive().isoformat(), f"Retry succeeded (was {txn['status']})", txn_id)
                )
                conn.commit()
                logger.info(f"Txn {txn_id}: RETRY TRANSFERRED ${txn['artist_payout_cents']/100:.2f} -> {artist_row['stripe_connect_account_id']}")
                _send_payout_email(conn, txn)
                _send_admin_alert(conn, f"✅ Stalled Transfer Resolved (Txn #{txn_id})",
                    f"""<p><strong>{_get_gig_summary(conn, txn)}</strong></p>
                    <p>Previously stalled transfer (<code>{txn['status']}</code>) completed successfully.</p>
                    <p>Artist received: <strong>${txn['artist_payout_cents']/100:.2f}</strong></p>""")
            except Exception as e:
                logger.error(f"Txn {txn_id}: Retry transfer still failing - {e}")

        # ---- POLL STRIPE for 'transferred' transactions that may now be paid ----
        # transfer.paid webhook is incompatible with v2 event destinations, so we poll instead.
        transferred = conn.execute("""
            SELECT t.id, t.stripe_transfer_id,
                   COALESCE(t.transaction_type, 'single') as transaction_type,
                   t.to_user_id, t.artist_id,
                   eps.stripe_connect_account_id
            FROM transactions t
            LEFT JOIN entity_payment_settings eps
              ON eps.entity_type = 'artist' AND eps.entity_id = t.artist_id
            WHERE t.status = 'transferred'
              AND t.stripe_transfer_id IS NOT NULL
              AND t.stripe_transfer_id != ''
              AND t.transaction_type IN ('artist_payout', 'single')
            ORDER BY t.id ASC
        """).fetchall()

        if transferred and has_stripe_key:
            logger.info(f"Polling {len(transferred)} transferred txn(s) for bank settlement...")
            for txn in transferred:
                try:
                    connect_acct = txn["stripe_connect_account_id"]

                    # Step 1: confirm the transfer itself is not reversed
                    tr = stripe.Transfer.retrieve(txn["stripe_transfer_id"])
                    if not tr or getattr(tr, "reversed", False):
                        continue

                    # Step 2: check whether THIS transfer's funds have been
                    # paid out to the artist's bank.
                    # PROD BUG FIX (May 11 2026): the original logic marked
                    # bank_settled=True if the connected account had ANY past
                    # paid payout — completely unrelated to this transfer.
                    # Result: brand-new transfers got prematurely marked
                    # 'paid' because the artist had a payout from days/weeks
                    # ago. Fix: ask Stripe directly about THIS transfer's
                    # destination balance_transaction status. The status
                    # goes pending → available → paid (= consumed by a real
                    # Stripe payout to bank).
                    bank_settled = False
                    # Capture the BT status + the artist account's
                    # next-payout estimate so the artist UI can render
                    # a 3-state label ("at Stripe (hold)" / "available
                    # — payout queued <date>" / "paid"). Written below
                    # regardless of bank_settled outcome.
                    bt_status_snapshot = None
                    bt_created_snapshot = None
                    payout_expected_at = None
                    if connect_acct and getattr(tr, "destination_payment", None):
                        try:
                            dest_charge = stripe.Charge.retrieve(
                                tr.destination_payment, stripe_account=connect_acct
                            )
                            # FIX (Jun 19 2026 — pass 9): revert the May 26 2026
                            # "destination_payment succeeded = paid" shortcut.
                            # That shortcut marked the row 'paid' as soon as the
                            # money landed in the artist's Stripe Connect
                            # account, but the artist hadn't actually received
                            # anything in their bank yet — Stripe Connect
                            # holds the funds for the rolling-reserve window
                            # (default 2 days for new accounts) then queues a
                            # payout. From the venue+artist's perspective:
                            #   "transferred" = money sent toward the artist
                            #   "paid"        = money is in the artist's BANK
                            # The shortcut conflated the two — so the GigsFill
                            # page said "Paid ✓" days before the bank deposit
                            # actually showed up. Users hated this.
                            # Strict criterion now: only mark paid when Stripe
                            # has actually consumed the balance transaction in
                            # a payout (status='paid') OR when the BT has been
                            # 'available' for at least 3 days (typical max
                            # rolling reserve — by then a payout has fired in
                            # any reasonable account configuration).
                            bt_id = getattr(dest_charge, "balance_transaction", None)
                            if bt_id:
                                bt_id_str = bt_id if isinstance(bt_id, str) else bt_id.id
                                bt = stripe.BalanceTransaction.retrieve(
                                    bt_id_str, stripe_account=connect_acct
                                )
                                _status = getattr(bt, "status", "")
                                bt_status_snapshot = _status
                                bt_created_snapshot = getattr(bt, "created", None)
                                if _status == "paid":
                                    bank_settled = True
                                elif _status == "available":
                                    try:
                                        import time as _time
                                        if _time.time() - getattr(bt, "created", 0) >= 3 * 86400:
                                            bank_settled = True
                                    except Exception:
                                        pass
                                # Pull the artist account's next-payout
                                # estimate while we have it open. Only
                                # write it if this BT is 'available'
                                # (i.e. eligible to be in the next
                                # payout) — otherwise the date is
                                # misleading.
                                if _status == "available":
                                    try:
                                        payouts = stripe.Payout.list(
                                            limit=1, status="pending",
                                            stripe_account=connect_acct
                                        )
                                        if payouts and payouts.data:
                                            payout_expected_at = getattr(
                                                payouts.data[0], "arrival_date", None
                                            )
                                    except Exception:
                                        pass
                        except stripe.error.PermissionError:
                            # Connected account hasn't granted balance read
                            # permission — fall back to a strict platform-side
                            # check: only mark paid if our PLATFORM balance_tx
                            # is available AND ≥2 days old (long enough for
                            # any reasonable payout schedule to have fired).
                            # Still conservative; better to say "Processing"
                            # for an extra day than wrongly say "Paid".
                            bt_id = getattr(tr, "balance_transaction", None)
                            if bt_id:
                                try:
                                    bt_id_str = bt_id if isinstance(bt_id, str) else bt_id.id
                                    bt = stripe.BalanceTransaction.retrieve(bt_id_str)
                                    if getattr(bt, "status", "") == "available":
                                        import time as _time
                                        if _time.time() - getattr(bt, "created", 0) >= 3 * 86400:
                                            bank_settled = True
                                except Exception:
                                    pass
                        except Exception as pe:
                            logger.warning(f"Txn {txn['id']}: bal_tx check failed — {pe}")

                    # Cache the bank-settlement snapshot for the UI even
                    # when bank_settled=False — so the artist sees
                    # "pending review at Stripe" vs "available, payout
                    # expected Jun 24" instead of a generic "Processing".
                    # Convert Stripe's epoch arrival_date to ISO date.
                    payout_expected_iso = None
                    if payout_expected_at:
                        try:
                            from datetime import datetime as _dt, timezone as _tz
                            payout_expected_iso = _dt.fromtimestamp(
                                int(payout_expected_at), tz=_tz.utc
                            ).date().isoformat()
                        except Exception:
                            pass
                    try:
                        conn.execute(
                            """UPDATE transactions
                               SET bank_settlement_status = ?,
                                   bank_settlement_status_at = CURRENT_TIMESTAMP,
                                   payout_expected_at = ?
                               WHERE id = ?""",
                            (bt_status_snapshot, payout_expected_iso, txn["id"]),
                        )
                        conn.commit()
                    except Exception as _se:
                        logger.warning(f"Txn {txn['id']}: snapshot write failed — {_se}")

                    if bank_settled:
                        conn.execute(
                            "UPDATE transactions SET status = 'paid', notes = COALESCE(notes || ' | ', '') || 'Bank payout confirmed' WHERE id = ?",
                            (txn["id"],)
                        )
                        conn.commit()
                        logger.info(f"Txn {txn['id']}: Bank payout confirmed — marked paid")
                        # Audit fix (May 2026 part 9): drop an in-app notification
                        # on the transferred → paid transition so the artist sees
                        # "Paid ✓" in their Activity Center, not just a silent
                        # change in the Payments tab. Fans out to all entity_users.
                        try:
                            from backend.db import SessionLocal as _SLn
                            from sqlalchemy import text as _txt
                            _ndb = _SLn()
                            try:
                                _gid = txn["gig_id"] if "gig_id" in txn.keys() else None
                                _gigrow = _ndb.execute(
                                    _txt("""SELECT g.id, g.date, v.venue_name
                                            FROM gigs g JOIN venues v ON v.id = g.venue_id
                                            WHERE g.id = :gid"""),
                                    {"gid": _gid}
                                ).mappings().first()
                                if _gigrow and txn["artist_id"]:
                                    _nsvc.notify_artist_team(
                                        _ndb, txn["artist_id"], 'payout_paid',
                                        f"Paid — {_gigrow['venue_name']}",
                                        f"Your payout for the gig at {_gigrow['venue_name']} "
                                        f"on {_gigrow['date']} is now in your bank account.",
                                        gig_id=_gid)
                                    _ndb.commit()
                            finally:
                                _ndb.close()
                        except Exception as _ne:
                            logger.warning(f"Txn {txn['id']}: paid-notification create failed: {_ne}")
                        try:
                            from backend.routes.affiliate import accrue_affiliate_earnings
                            from backend.db import SessionLocal as _SL
                            _aff_db = _SL()
                            try:
                                accrue_affiliate_earnings(_aff_db, txn["id"])
                            finally:
                                _aff_db.close()
                        except Exception as _ae:
                            logger.warning(f"Affiliate accrual error for txn {txn['id']}: {_ae}")
                except Exception as e:
                    logger.warning(f"Txn {txn['id']}: Transfer poll failed — {e}")

        # ---- STALE 'transferred' sweep (May 2026 part 9) ----
        # Detect transactions stuck in 'transferred' (= "Processing" on artist UI)
        # for >14 days. The polling loop above should normally flip these to 'paid'
        # once the destination charge succeeds, but if a row consistently fails the
        # poll (e.g. the destination_payment is missing or Stripe API errors), it
        # sits silently in "Processing" forever. Surface them so admin can manually
        # reconcile via the Admin → Payments page. Rate-limited to one alert per
        # 24h via a marker row on platform_settings.
        try:
            stale = conn.execute("""
                SELECT t.id, t.gig_id, t.processed_at, v.venue_name,
                       COALESCE(a.name, 'unknown') as artist_name
                FROM transactions t
                LEFT JOIN gigs g ON g.id = t.gig_id
                LEFT JOIN venues v ON v.id = g.venue_id
                LEFT JOIN artists a ON a.id = t.artist_id
                WHERE t.status = 'transferred'
                  AND t.transaction_type IN ('artist_payout', 'single')
                  AND t.processed_at IS NOT NULL
                  AND t.processed_at <= datetime('now', '-14 days')
                ORDER BY t.processed_at ASC
                LIMIT 50
            """).fetchall()
            if stale:
                # Throttle: only alert once per 24h regardless of row count
                _last_alert = conn.execute(
                    "SELECT setting_value FROM platform_settings WHERE setting_key = '_stale_transferred_last_alert'"
                ).fetchone()
                from datetime import datetime, timedelta
                throttle_ok = True
                if _last_alert and _last_alert[0]:
                    try:
                        _la = datetime.fromisoformat(_last_alert[0].replace("Z", ""))
                        throttle_ok = (utcnow_naive() - _la) > timedelta(hours=24)
                    except Exception:
                        pass
                if throttle_ok:
                    _rows_html = "".join(
                        f"<li>Txn #{r['id']} — {r['venue_name']} → {r['artist_name']} "
                        f"(transferred {r['processed_at']})</li>" for r in stale
                    )
                    _send_admin_alert(
                        conn,
                        f"Stale 'Processing' payouts — {len(stale)} txn(s) >14 days old",
                        f"<p>{len(stale)} artist payout(s) have been stuck in <code>transferred</code> "
                        f"(= 'Processing' on artist UI) for more than 14 days. The dest-payment polling "
                        f"loop did not transition them to <code>paid</code>. Investigate via Admin → "
                        f"Payments and either re-fire the poll or mark resolved manually.</p>"
                        f"<ul>{_rows_html}</ul>"
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO platform_settings (setting_key, setting_value) VALUES ('_stale_transferred_last_alert', ?)",
                        (utcnow_naive().isoformat() + "Z",)
                    )
                    conn.commit()
                    logger.warning(f"[STALE_PROCESSING] Alerted admin: {len(stale)} txns stuck in transferred >14d")
        except Exception as _spe:
            logger.warning(f"Stale-transferred sweep failed: {_spe}")

        # ---- POLL STRIPE for async PaymentIntent failures ----
        # payment_intent.payment_failed webhooks are v1 events incompatible with v2 destinations.
        # Poll any 'charged' txns whose PI may have failed asynchronously.
        charged_pending = conn.execute("""
            SELECT t.id, t.stripe_payment_intent_id
            FROM transactions t
            WHERE t.status = 'charged'
              AND t.stripe_payment_intent_id IS NOT NULL
              AND t.stripe_payment_intent_id != ''
              AND t.processed_at >= datetime('now', '-3 days')
            ORDER BY t.id ASC
        """).fetchall()

        if charged_pending and has_stripe_key:
            for txn in charged_pending:
                try:
                    pi = stripe.PaymentIntent.retrieve(txn["stripe_payment_intent_id"])
                    pi_status = getattr(pi, "status", "")
                    if pi_status in ("canceled", "requires_payment_method"):
                        err = getattr(pi, "last_payment_error", None)
                        reason = (err.get("message") if isinstance(err, dict) else getattr(err, "message", "")) if err else "Async payment failure"
                        conn.execute(
                            "UPDATE transactions SET status = 'charge_retry', notes = COALESCE(notes || ' | ', '') || ? WHERE id = ?",
                            (f"Async PI failed ({pi_status}): {reason}", txn["id"])
                        )
                        conn.commit()
                        logger.warning(f"Txn {txn['id']}: PI {txn['stripe_payment_intent_id']} async failure ({pi_status}) → charge_retry")
                except Exception as e:
                    logger.warning(f"Txn {txn['id']}: PI poll failed — {e}")

        # ---- PARENT venue_charge ROLL-UP (Jul 2026 audit fix) ----
        # After all artist_payout children of a venue_charge settle to
        # 'paid' or 'transferred', mark the parent as 'paid'. Without
        # this sweep the parent stayed at 'charged' forever, causing:
        #   - Admin analytics `total_revenue_cents` (SUM WHERE status IN
        #     ('paid','transferred','completed')) to read $0 for gigs that
        #     were fully settled
        #   - `pending_payments_cents` (which includes 'charged') to grow
        #     unbounded even though the money moved
        #   - Per-status admin dashboard buckets to stay stuck
        # Verified in prod: 5 rows > 30 days old with all children paid.
        try:
            stuck_parents = conn.execute("""
                SELECT p.id
                FROM transactions p
                WHERE p.transaction_type = 'venue_charge'
                  AND p.status = 'charged'
                  AND NOT EXISTS (
                      SELECT 1 FROM transactions c
                      WHERE c.parent_transaction_id = p.id
                        AND c.transaction_type = 'artist_payout'
                        AND c.status NOT IN ('paid', 'transferred', 'payment_cancelled', 'account_deleted')
                  )
                  AND EXISTS (
                      SELECT 1 FROM transactions c
                      WHERE c.parent_transaction_id = p.id
                        AND c.transaction_type = 'artist_payout'
                        AND c.status IN ('paid', 'transferred')
                  )
            """).fetchall()
            for _sp in stuck_parents:
                conn.execute(
                    "UPDATE transactions SET status = 'paid', notes = COALESCE(notes,'') || ' [parent auto-rolled up from charged]' WHERE id = ?",
                    (_sp["id"],)
                )
                logger.info(f"[PARENT_ROLLUP] venue_charge txn {_sp['id']} → paid (all children settled)")
            if stuck_parents:
                conn.commit()
        except Exception as _rup_e:
            logger.error(f"[PARENT_ROLLUP] sweep failed: {_rup_e}")

        # ---- POLL Stripe Connect accounts for artist payout restrictions ----
        # account.updated webhooks fire as v2 events which our handler may not receive.
        # Re-verify any artist whose transfers are stalled to catch silent account restrictions.
        stalled_artists = conn.execute("""
            SELECT DISTINCT eps.stripe_connect_account_id, a.id as artist_id, a.name as artist_name
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            JOIN artists a ON a.id = t.artist_id
            JOIN entity_payment_settings eps ON eps.entity_id = a.id AND eps.entity_type = 'artist'
            WHERE t.status IN ('transfer_failed', 'pending_transfer')
              AND eps.stripe_connect_account_id IS NOT NULL
              AND eps.stripe_connect_onboarding_complete = 1
        """).fetchall()

        if stalled_artists and has_stripe_key:
            for row in stalled_artists:
                try:
                    acct = stripe.Account.retrieve(row["stripe_connect_account_id"])
                    payouts_ok = bool(getattr(acct, "payouts_enabled", False))
                    charges_ok = bool(getattr(acct, "charges_enabled", False))
                    if not payouts_ok:
                        conn.execute(
                            "UPDATE entity_payment_settings SET stripe_connect_onboarding_complete = 0 WHERE stripe_connect_account_id = ?",
                            (row["stripe_connect_account_id"],)
                        )
                        conn.commit()
                        logger.warning(f"Polled: artist {row['artist_id']} ({row['artist_name']}) Connect account payouts disabled — flagged")
                except Exception as e:
                    logger.warning(f"Artist account poll failed for {row['stripe_connect_account_id']}: {e}")

        conn.close()

    except ImportError:
        logger.error("[PayoutScheduler] stripe package not installed — payments CANNOT process")
        try:
            conn2 = _raw_db_conn()
            conn2.row_factory = sqlite3.Row
            _send_admin_alert(conn2, "CRITICAL: Stripe Package Not Installed",
                "<p>The payout scheduler cannot run because the <code>stripe</code> Python package is not installed on the server.</p>"
                "<p>Run: <code>pip install stripe</code> and restart the service.</p>")
            conn2.close()
        except Exception:
            pass
    except Exception as e:
        logger.error(f"Payout scheduler error: {e}", exc_info=True)
        try:
            conn2 = _raw_db_conn()
            conn2.row_factory = sqlite3.Row
            _send_admin_alert(conn2, "Payout Scheduler Error",
                f"<p>The payout scheduler encountered an unexpected error:</p>"
                f"<p><code>{str(e)[:500]}</code></p>"
                f"<p>Check server logs for full details.</p>")
            conn2.close()
        except Exception:
            pass


def _transfer_to_artists(conn, stripe, payout_rows, charge_id, venue_id, parent_txn_id, venue_charge_cents):
    """Transfer payout to each artist. Called after venue charge succeeds."""
    smtp_settings = _get_smtp_settings(conn)
    for payout in payout_rows:
        payout_id  = payout["id"]
        to_user_id = payout["to_user_id"]
        # CRITICAL FIX (May 13 2026): the previous query joined on
        # artists.user_id which fans out to ALL artists owned by the same
        # user account (multi-user / multi-artist accounts). .fetchone()
        # returned whichever artist had the lowest id, sending the payout
        # to the wrong Connect account. Use the transaction's artist_id
        # directly — that's the authoritative pointer to the artist this
        # payout is for. This is the same bug pattern fixed in the payout
        # email path last week (changelog 2026-05-11).
        artist_id_for_txn = payout["artist_id"] if "artist_id" in payout.keys() else None
        if artist_id_for_txn:
            artist_row = conn.execute("""
                SELECT stripe_connect_account_id, stripe_connect_onboarding_complete
                FROM entity_payment_settings
                WHERE entity_type = 'artist' AND entity_id = ?
            """, (artist_id_for_txn,)).fetchone()
        else:
            # Legacy fallback for rows without artist_id (very old data)
            artist_row = conn.execute("""
                SELECT eps.stripe_connect_account_id, eps.stripe_connect_onboarding_complete
                FROM entity_payment_settings eps
                JOIN artists a ON a.id = eps.entity_id AND eps.entity_type = 'artist'
                WHERE a.user_id = ?
            """, (to_user_id,)).fetchone()

        if not artist_row or not artist_row["stripe_connect_account_id"] or not artist_row["stripe_connect_onboarding_complete"]:
            conn.execute(
                "UPDATE transactions SET status = 'pending_transfer', notes = ? WHERE id = ?",
                ("Artist has not completed Stripe Connect onboarding", payout_id)
            )
            conn.commit()
            logger.warning(f"Payout {payout_id}: Artist not onboarded — pending_transfer")
            try:
                # GO-LIVE AUDIT FIX (May 13 2026): use txn.artist_id directly
                # so the onboarding email reaches the artist who is actually
                # missing a Connect account. Previous user_id lookup would
                # have emailed Fridays Past about an onboarding issue that
                # was Fifty Proof's, on multi-artist accounts.
                _aid = payout["artist_id"] if "artist_id" in payout.keys() else None
                if _aid:
                    a_info = conn.execute("SELECT id, name FROM artists WHERE id = ?", (_aid,)).fetchone()
                else:
                    a_info = conn.execute("SELECT a.id, a.name FROM artists a WHERE a.user_id = ?", (to_user_id,)).fetchone()
                if a_info:
                    # Template: `artist_payout_onboarding_required`. The name
                    # was the one unescaped value left in this module's mail.
                    _ob_vars = {'artist_name': _esc(a_info['name'] or 'there')}
                    _ob_subject, _ob_body = _render_template(
                        conn, 'artist_payout_onboarding_required', _ob_vars,
                        'Action required: finish your payment setup to get paid',
                        """<p>Hi {{artist_name}},</p>
                            <p>Payment for your gig has been collected from the venue, but we
                            can't send your payout yet — your Stripe account is not fully
                            set up.</p>
                            <p>Log into GigsFill, go to your Payments tab, and complete Stripe
                            Connect onboarding. Your payout will be sent automatically once
                            done.</p>
                            <p>— The GigsFill Team</p>""")
                    for email in _get_entity_emails(conn, 'artist', a_info["id"]):
                        _send_html_email(smtp_settings, email, _ob_subject, _ob_body,
                            template_key='artist_payout_onboarding_required')
            except Exception as e:
                logger.error(f"Artist onboarding notification error: {e}")
            _send_admin_alert(conn, f"Artist Not Onboarded — Transfer Blocked (Payout #{payout_id})",
                f"""<p>Venue charged ${venue_charge_cents/100:.2f} for Gig #{payout['gig_id']} but artist is not onboarded.</p>
                <p>Payout of ${payout['artist_payout_cents']/100:.2f} is held until artist completes Stripe Connect.</p>""")
            continue

        try:
            # sqlite3.Row doesn't have .get() — bracket indexing only.
            if (payout["artist_payout_cents"] or 0) <= 0:
                logger.error(f"Payout {payout_id}: artist_payout_cents={payout['artist_payout_cents']} — SKIPPING zero/negative transfer")
                conn.execute(
                    "UPDATE transactions SET status = 'transfer_failed', notes = ? WHERE id = ?",
                    ("Blocked: artist_payout_cents is zero or negative", payout_id)
                )
                conn.commit()
                continue

            _ptail, _pmeta = _payout_context(conn, payout["gig_id"])
            transfer_kwargs = dict(
                amount=payout["artist_payout_cents"],
                currency="usd",
                destination=artist_row["stripe_connect_account_id"],
                metadata={
                    "gig_id": str(payout["gig_id"]),
                    "transaction_id": str(payout_id),
                    "parent_transaction_id": str(parent_txn_id),
                    "platform": "gigsfill",
                    **_pmeta,
                },
                description=f"GigsFill Gig #{payout['gig_id']} artist payout{_ptail}"
            )
            if charge_id:
                transfer_kwargs["source_transaction"] = charge_id
            # Idempotency key: prevents duplicate transfers if a network
            # hiccup causes us to retry an already-succeeded Stripe call.
            # Tied to the payout transaction row id, which is unique.
            transfer = stripe.Transfer.create(
                idempotency_key=f"payout_{payout_id}_transfer",
                **transfer_kwargs,
            )
            conn.execute(
                "UPDATE transactions SET status = 'transferred', stripe_transfer_id = ?, processed_at = ? WHERE id = ?",
                (transfer.id, utcnow_naive().isoformat(), payout_id)
            )
            conn.commit()
            logger.info(f"Payout {payout_id}: TRANSFERRED ${payout['artist_payout_cents']/100:.2f} -> {artist_row['stripe_connect_account_id']}")
            _send_payout_email(conn, payout)
            # Accrue affiliate earnings on transfer (don't wait for poll to confirm 'paid')
            try:
                from backend.routes.affiliate import accrue_affiliate_earnings
                from backend.db import SessionLocal as _SL
                _aff_db = _SL()
                try:
                    accrue_affiliate_earnings(_aff_db, payout_id)
                finally:
                    _aff_db.close()
            except Exception as _ae:
                logger.warning(f"Affiliate accrual error (transferred) txn {payout_id}: {_ae}")

        except Exception as e:
            conn.execute(
                "UPDATE transactions SET status = 'transfer_failed', notes = ? WHERE id = ?",
                (f"Transfer failed: {str(e)[:200]}", payout_id)
            )
            conn.commit()
            logger.error(f"Payout {payout_id}: TRANSFER FAILED - {e}")
            _send_transfer_failed_emails(conn, payout, venue_id)
            _send_admin_alert(conn, f"Transfer Failed — Artist NOT Paid (Payout #{payout_id})",
                f"""<p><strong>{_get_gig_summary(conn, payout)}</strong></p>
                <p>Venue charged ${venue_charge_cents/100:.2f} but transfer to artist failed.</p>
                <p><strong>Error:</strong> {str(e)[:200]}</p>
                <p>Artist payout: ${payout['artist_payout_cents']/100:.2f}</p>""")



def _isolate_txn_failure(conn, txn, err):
    """One venue's broken row must not stop everybody else's money.

    2026-11-18. The `sqlite3.Row.get` crash (known issue 42) was an
    *instance* of a class of problem: the `for txn in pending` loop in
    `process_payouts_now` had no per-iteration handler, so a defect
    anywhere in its 300-line body propagated to the function-level
    `except` at the bottom and **every remaining venue in `pending` was
    silently skipped for that hour**. Fixing the `.get` closed the
    instance; this closes the class.

    What this does NOT do:

      * It does not touch the transaction's status, and it does not
        touch `charge_attempts`. The row is left at 'processing' and the
        reaper at the top of the sweep reverts anything stuck there for 15
        minutes back to 'scheduled'. The idempotency key is scoped per
        (gig, txn, ATTEMPT), so leaving the counter alone is what makes
        the retry reuse the same key and get Stripe's cached response --
        the transient-network branch in the loop leaves it alone for
        exactly the same reason. Bumping it here would mint a new key and
        double-charge a card whose first PaymentIntent had in fact
        succeeded. Reverting the status here would race a PaymentIntent
        that may already be in flight and whose outcome we cannot see.
      * It does not catch payment failures. A declined card is handled by
        `_handle_charge_failure` inside the loop body and never arrives
        here. Anything that does arrive here is a BUG, and is logged and
        alerted as one.

    The admin alert is claimed once per gig, because a deterministic defect
    would otherwise send the same mail every hour for as long as the row
    stays due.
    """
    txn_id = gig_id = venue_id = None
    try:
        keys = txn.keys()
        txn_id = txn["id"] if "id" in keys else None
        gig_id = txn["gig_id"] if "gig_id" in keys else None
        venue_id = txn["venue_id"] if "venue_id" in keys else None
        amount = (txn["venue_charge_cents"] if "venue_charge_cents" in keys else None) \
            or (txn["amount_cents"] if "amount_cents" in keys else None) or 0
    except Exception:
        amount = 0

    logger.error(
        f"[TXN_ISOLATED] txn {txn_id} (gig {gig_id}, venue {venue_id}, "
        f"${amount / 100:,.2f}) raised {type(err).__name__}: {err} — left at "
        f"'processing' for the reaper; the rest of this sweep continues",
        exc_info=True,
    )

    try:
        if not _claim_once(conn, gig_id, venue_id, "admin_txn_isolated"):
            return
        vname = f"Venue #{venue_id}"
        try:
            v = conn.execute("SELECT venue_name FROM venues WHERE id = ?",
                             (venue_id,)).fetchone()
            if v and v["venue_name"]:
                vname = v["venue_name"]
        except Exception:
            pass
        _send_admin_alert(
            conn,
            f"BUG in the payout sweep — txn #{txn_id} ({vname})",
            f"""<p>Processing transaction <strong>#{txn_id}</strong> for
            <strong>{_esc(vname)}</strong> (gig {gig_id},
            <strong>${amount / 100:,.2f}</strong>) raised an exception. This is
            not a declined card — a decline is handled normally and never
            reaches this alert. <strong>This is a defect.</strong></p>
            <p><code>{_esc(type(err).__name__)}: {_esc(str(err)[:400])}</code></p>
            <p>The transaction was left at <code>processing</code> and the
            stale-processing reaper will return it to <code>scheduled</code>
            within 15 minutes, so it will be retried on a later sweep. Every
            other venue in this sweep was processed normally — before
            2026-11-18 they would all have been skipped.</p>
            <p>Full traceback is in <code>journalctl -u gigsfill-scheduler</code>,
            tagged <code>[TXN_ISOLATED]</code>.</p>"""
        )
    except Exception as alert_err:
        logger.error(f"[TXN_ISOLATED] could not alert for txn {txn_id}: {alert_err}")


def _claim_once(conn, gig_id, venue_id, key):
    """True the first time this (gig, key) is claimed, False ever after.

    `gig_email_log` has UNIQUE(gig_id, notification_key), so the claim is
    ATOMIC -- which matters because the charge-failure paths are reached
    from two processes: the scheduler's daily retry and the API's
    `payment_intent.payment_failed` webhook. A SELECT over `notifications`
    would race between them, and would also re-fire after the venue
    deleted the row from their own feed.

    `INSERT OR IGNORE` is translated to `ON CONFLICT DO NOTHING` on
    Postgres (`db.py:182`), and `rowcount` is 0/1 on both engines.
    """
    if not gig_id or not venue_id:
        return False
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO gig_email_log "
            "(gig_id, venue_id, notification_key, sent_at) "
            "VALUES (?, ?, ?, datetime('now'))", (gig_id, venue_id, key))
        getattr(conn, "connection", conn).commit()
        return (cur.rowcount or 0) > 0
    except Exception as e:
        logger.warning(f"claim '{key}' for gig {gig_id} failed: {e}")
        return False


def _notify_venue_charge_failed(conn, txn, venue_id, reason, final=False):
    """The venue's activity row when its charge fails (2026-11-18).

    It had the emails and nothing else: a declined card left no trace in
    the Activity Center, which is the one place a venue looks to find out
    what happened to its money.

    **Two rows per charge, maximum, on the state TRANSITIONS rather than
    the attempts.** `MAX_CHARGE_ATTEMPTS` is 3 and retries fire daily, so a
    row per attempt would be three near-identical entries for one event --
    and attempt 2 is not news, nothing changed and the venue already knows.
    What IS news is the first failure (fix your card, we retry tomorrow)
    and giving up (we could not collect, you are suspended, the artists
    have been told), which have different consequences.

    Not gated on any email preference: these two emails are deliberately
    ungated too, because "we could not take your money" and "your venue is
    suspended" are not messages you opt out of.
    """
    try:
        gig_id = txn["gig_id"] if "gig_id" in txn.keys() else None
        key = ("venue_payment_suspended" if final else "venue_payment_failed")
        if not _claim_once(conn, gig_id, venue_id, key):
            return
        _cents = (txn["venue_charge_cents"] if "venue_charge_cents" in txn.keys() else None) \
            or (txn["amount_cents"] if "amount_cents" in txn.keys() else None) or 0
        _amt = f"${_cents / 100:,.2f}"
        try:
            from backend.services import gig_artists as _ga
            _acts = _ga.name_list(_ga.slots_on_raw(conn, gig_id)) or "the artist"
            _plural = len(_ga.names(_ga.slots_on_raw(conn, gig_id))) > 1
        except Exception:
            _acts, _plural = "the artist", False
        _when = ""
        try:
            _d = conn.execute("SELECT date FROM gigs WHERE id = ?", (gig_id,)).fetchone()
            if _d and _d["date"]:
                _when = f" for the {format_email_date(_d['date'])} gig"
        except Exception:
            pass
        # A Stripe decline message is free text and can be long; the
        # Activity Center row is one line.
        _why = (str(reason or "").strip())[:120]

        if final:
            title = "Venue Suspended"
            msg = (f"We could not collect {_amt}{_when} after "
                   f"{MAX_CHARGE_ATTEMPTS} attempts, so this venue is suspended "
                   f"and hidden from artists. {_acts} "
                   f"{'have' if _plural else 'has'} been told. Add a valid card "
                   f"in the Payments tab to reactivate.")
        else:
            title = "Payment Failed"
            msg = (f"We could not charge {_amt}{_when}. We will try again "
                   f"tomorrow — update your card in the Payments tab so "
                   f"{_acts} {'get' if _plural else 'gets'} paid.")
        if _why:
            msg += f" ({_why})"

        from backend.db import SessionLocal as _SLf
        _ndb = _SLf()
        try:
            _nsvc.notify_venue_team(_ndb, venue_id, key, title, msg,
                                    gig_id=gig_id)
            _ndb.commit()
        finally:
            _ndb.close()
        logger.info(f"Venue {venue_id} notified in-app: {key} (gig {gig_id})")
    except Exception as e:
        logger.warning(f"venue charge-failure notification failed: {e}")


def _notify_admins_of_suspension(conn, txn, venue_id, reason):
    """Tell GigsFill that a venue just stopped being able to pay.

    2026-11-18: nothing did. An artist *transfer* failing alerts admin
    (`_send_admin_alert` further down this file), and a zero-pay booking
    notifies every admin (routes/gigs.py:_flag_zero_pay_booking) -- but a
    venue's card dying three times, the venue being suspended and an
    artist going unpaid alerted nobody on our side. The only trace was one
    `logger.error` line in a journal nobody tails, and the Payments
    Console's `needs_attention` counter did not even count
    `payment_failed` (fixed in routes/admin_payments.py the same day).

    One alert per unpaid GIG, not per venue: each one is a different
    artist who played and has not been paid, which is the thing an
    operator has to act on. Deduped through `_claim_once`, so the webhook
    and the scheduler cannot both fire it.

    The email carries the venue's WHOLE exposure, not just this gig, so
    the shape of the problem (one expired card vs. a venue walking away)
    is visible without opening the console.
    """
    try:
        gig_id = txn["gig_id"] if "gig_id" in txn.keys() else None
        if not _claim_once(conn, gig_id, venue_id, "admin_payment_failed"):
            return

        v = conn.execute(
            "SELECT venue_name, city, state FROM venues WHERE id = ?",
            (venue_id,)).fetchone()
        vname = (v["venue_name"] if v else None) or f"Venue #{venue_id}"
        where = ""
        if v and v["city"]:
            where = f" ({v['city']}, {v['state'] or ''})".rstrip(" ,)") + ")"

        _cents = (txn["venue_charge_cents"] if "venue_charge_cents" in txn.keys() else None) \
            or (txn["amount_cents"] if "amount_cents" in txn.keys() else None) or 0
        amt = f"${_cents / 100:,.2f}"

        # Everything this venue still owes, across every gig. `transactions`
        # has no venue_id; the venue comes from the gig, as in the sweep.
        try:
            tot = conn.execute(
                """SELECT COUNT(*) AS n,
                          COALESCE(SUM(COALESCE(t.venue_charge_cents, t.amount_cents)), 0) AS c
                     FROM transactions t JOIN gigs g ON g.id = t.gig_id
                    WHERE g.venue_id = ?
                      AND t.status IN ('payment_failed', 'charge_retry')
                      AND t.transaction_type IN ('venue_charge', 'single')""",
                (venue_id,)).fetchone()
            owed_n, owed_c = (tot["n"] or 0), (tot["c"] or 0)
        except Exception:
            owed_n, owed_c = 1, _cents

        try:
            from backend.services import gig_artists as _ga
            _slots = _ga.slots_on_raw(conn, gig_id)
            acts = _ga.name_list(_slots) or "the artist"
            many = len(_ga.names(_slots)) > 1
        except Exception:
            acts, many = "the artist", False

        gdate = ""
        try:
            d = conn.execute("SELECT date FROM gigs WHERE id = ?", (gig_id,)).fetchone()
            if d and d["date"]:
                gdate = format_email_date(d["date"])
        except Exception:
            pass

        why = (str(reason or "").strip())[:200]
        msg = (f"{vname} failed {MAX_CHARGE_ATTEMPTS} charge attempts for the "
               f"{gdate or 'gig'} ({amt}) and is now suspended. {acts} "
               f"{'have' if many else 'has'} been emailed and "
               f"{'are' if many else 'is'} unpaid. This venue now owes {owed_n} "
               f"charge(s), ${owed_c / 100:,.2f} in total. Adding a working "
               f"card re-queues them automatically — no admin action needed "
               f"unless they never do. Reason: {why or 'not given'}")

        from backend.db import SessionLocal as _SLa
        from backend.services.notification_service import create_notification as _cn
        _adb = _SLa()
        try:
            from sqlalchemy import text as _sat
            admins = _adb.execute(_sat(
                "SELECT id FROM users WHERE "
                "LOWER(COALESCE(CAST(is_admin AS TEXT), 'false')) IN ('true','1')"
            )).mappings().all()
            for au in admins:
                # 'admin' is the one audience that is never filtered: an
                # operator alert must reach whoever is on duty whatever
                # page they are looking at, so it carries no `entity_id`.
                _cn(_adb, au["id"], "admin_venue_payment_failed",
                    f"🚫 {vname} suspended — {acts} unpaid", msg,
                    gig_id=gig_id, venue_id=venue_id,
                    entity_type="admin")
            _adb.commit()
        finally:
            _adb.close()

        _send_admin_alert(
            conn,
            f"Venue Suspended — {vname} ({amt} uncollected)",
            f"""<p><strong>{_esc(vname)}</strong>{_esc(where)} failed
            {MAX_CHARGE_ATTEMPTS} charge attempts and has been suspended.</p>
            <table style="border-collapse:collapse;font-size:14px;">
              <tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Gig</td>
                  <td style="padding:3px 0;"><strong>{_esc(gdate or '—')}</strong>
                      (#{gig_id})</td></tr>
              <tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Uncollected</td>
                  <td style="padding:3px 0;"><strong>{_esc(amt)}</strong></td></tr>
              <tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Unpaid act(s)</td>
                  <td style="padding:3px 0;">{_esc(acts)}</td></tr>
              <tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Venue owes</td>
                  <td style="padding:3px 0;">{owed_n} charge(s),
                      <strong>${owed_c / 100:,.2f}</strong></td></tr>
              <tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Stripe said</td>
                  <td style="padding:3px 0;">{_esc(why or 'not given')}</td></tr>
            </table>
            <p>The venue is hidden from artists and blocked from posting,
            booking, blasting or approving. Their existing bookings are
            <strong>not</strong> cancelled — the artists keep their dates and
            have been told the payment is unresolved.</p>
            <p>When they add a working payment method the suspension lifts and
            every failed charge is re-queued automatically, which pays the
            artists. Admin → Platform Settings → <strong>Venue Flags</strong>
            lists everyone in this state.</p>"""
        )
        logger.error(
            f"ADMIN ALERTED: venue {venue_id} ({vname}) suspended, {amt} "
            f"uncollected on gig {gig_id}, {acts} unpaid"
        )
    except Exception as e:
        logger.warning(f"admin suspension alert failed for venue {venue_id}: {e}")


def _warn_artists_on_upcoming_gigs(conn, venue_id, exclude_gig_id=None, tz=None):
    """Warn every act holding a FUTURE date at a venue we just suspended.

    The owner's decision (2026-11-18) is **freeze, never cancel**: nobody
    loses a date they already agreed to because a venue's card expired. The
    obligation on the other side of that decision is that the artist is
    TOLD, and told now -- not the morning after they play, when their own
    charge fails and the per-gig notice finally goes out. An act with three
    Fridays booked at this venue was previously told about exactly none of
    them.

    One claim per gig, so this cannot repeat when the venue's next charge
    also fails, or when the webhook and the scheduler both reach it.

    **Claim every gig before opening the ORM session, not inside the loop.**
    `_claim_once` writes through the raw `conn`; `create_notification`
    writes through a `SessionLocal` that holds its transaction open until
    the commit at the end. Interleaving them means the session's open write
    transaction blocks the next `_claim_once`, SQLite returns "database is
    locked", and `_claim_once` answers False -- so on a venue with several
    upcoming dates the second act was silently never warned, and the only
    trace was a WARNING line. Two phases, no interleaving.

    Deliberately NOT an instruction to cancel. The gig may well go ahead
    and get paid; the artist simply gets to decide knowing the truth.

    **"Upcoming" is measured in the VENUE's timezone, not UTC.** Gig
    dates are venue-local naive, and SQLite's `date('now')` is UTC, which
    is 5-8 hours AHEAD of every US venue. So from about 4pm Pacific onward
    the UTC date is already tomorrow, and `date(g.date) > date('now')`
    silently dropped the gigs dated TOMORROW local -- the act playing
    soonest, the one the warning exists for. Charges process at 5pm
    venue-local, so failures cluster squarely inside that window; the bug
    would have hit nearly every real suspension. Every gig here belongs to
    the one suspended venue, so `venue_today` answers in that venue's own
    zone rather than the platform's. See the "three clocks" note in
    CLAUDE.md.
    """
    try:
        _today_local = venue_today(conn, venue_id, tz)
        gigs = conn.execute(
            """SELECT g.id, g.date FROM gigs g
                WHERE g.venue_id = ?
                  AND date(g.date) > date(?)
                  AND COALESCE(g.status, '') NOT IN ('cancelled', 'completed')
                ORDER BY g.date ASC""", (venue_id, _today_local)).fetchall()
        if not gigs:
            return 0

        # ---- phase 1: claim, on the raw connection alone ----------------
        work = []
        for g in gigs:
            gid = g["id"]
            if exclude_gig_id and gid == exclude_gig_id:
                continue
            try:
                from backend.services import gig_artists as _gaw
                acts = _gaw.taken(_gaw.slots_on_raw(conn, gid))
            except Exception as e:
                logger.warning(f"could not read acts on gig {gid}: {e}")
                continue
            if not acts:
                continue
            if not _claim_once(conn, gid, venue_id, "venue_suspended_upcoming"):
                continue
            ids = [s.get("artist_id") for s in acts if s.get("artist_id")]
            if ids:
                work.append((gid, format_email_date(g["date"]), ids))
        if not work:
            return 0

        v = conn.execute("SELECT venue_name FROM venues WHERE id = ?",
                         (venue_id,)).fetchone()
        vname = (v["venue_name"] if v else None) or "The venue"

        # ---- phase 2: the activity rows, one session, one commit --------
        from backend.db import SessionLocal as _SLw
        _wdb = _SLw()
        try:
            for gid, when, ids in work:
                for aid in ids:
                    msg = (f"{vname} has an unresolved payment problem and their "
                           f"account is suspended, and you have a booking there on "
                           f"{when}. The gig is NOT cancelled and your agreement "
                           f"stands — but please confirm directly with the venue, "
                           f"and contact GigsFill support if you would rather not "
                           f"play it.")
                    _nsvc.notify_artist_team(
                        _wdb, aid, "venue_suspended_upcoming",
                        f"Payment problem at {vname}", msg,
                        gig_id=gid, venue_id=venue_id)
            _wdb.commit()
        finally:
            _wdb.close()

        # ---- phase 3: the emails, which is what they will actually see --
        settings = _get_smtp_settings(conn)
        warned = 0
        # Template: `artist_venue_suspended_upcoming`, rendered per ARTIST
        # rather than per gig. The type and lineup rows are what THAT act's
        # own booking locked in, so on a multi-slot night one render for
        # the whole gig would name one act's lineup to all of them.
        for gid, when, ids in work:
            for aid in ids:
                variables = {
                    **_gp.email_lineup_vars(conn, gid, artist_id=aid),
                    'venue_name': _esc(vname),
                    'date': _esc(when),
                }
                subject, body = _render_template(
                    conn, 'artist_venue_suspended_upcoming', variables,
                    'Heads up about your {{date}} gig at {{venue_name}}',
                    """<p>Hi,</p>
                    <p>We could not collect payment from
                    <strong>{{venue_name}}</strong> for a recent gig, and
                    their account is now suspended. You have a booking
                    with them on <strong>{{date}}</strong>.</p>
                    <p><strong>That gig has not been cancelled</strong> and
                    your agreement still stands. We are telling you now
                    rather than the morning after you play.</p>
                    <p>What we would suggest: confirm the date directly with
                    the venue, and get a word from them about payment. If
                    you would rather not play it, contact GigsFill support
                    and we will help you out of it without penalty.</p>
                    <p>If the venue sorts their payment method out, the
                    suspension lifts automatically and nothing about your
                    booking changes.</p>
                    <p>&mdash; The GigsFill Team</p>""")
                for email in _get_entity_emails(conn, 'artist', aid):
                    _send_html_email(settings, email, subject, body,
                        template_key='artist_venue_suspended_upcoming')
                warned += 1
        if warned:
            logger.warning(
                f"Venue {venue_id} suspended: warned {warned} act(s) holding "
                f"future dates there"
            )
        return warned
    except Exception as e:
        logger.warning(f"upcoming-gig warning failed for venue {venue_id}: {e}")
        return 0


def _handle_charge_failure(conn, txn, venue_id, attempts, reason, tz):
    """Handle a failed charge attempt — retry or suspend"""
    txn_id = txn["id"]
    new_attempts = attempts + 1

    if new_attempts >= MAX_CHARGE_ATTEMPTS:
        conn.execute(
            """UPDATE transactions SET status = 'payment_failed',
               charge_attempts = ?, last_charge_attempt_at = ?,
               charge_failure_reason = ? WHERE id = ?""",
            (new_attempts, utcnow_naive().isoformat(), reason, txn_id)
        )
        conn.execute(
            """UPDATE venues SET payment_status = 'suspended',
               payment_suspended_at = ?,
               payment_suspension_reason = ? WHERE id = ?""",
            (utcnow_naive().isoformat(), f"Payment failed: {reason}", venue_id)
        )
        conn.commit()
        # Observability: include gig_id, artist_id, and dollar amount so an
        # operator scanning the error log can immediately tell whether this
        # is a $50 minor failure or a $5k high-stakes one — and which gig
        # and artist were affected.
        _amount_str = f"${(txn['amount_cents'] or 0)/100:.2f}"
        # 2026-11-18: these two were `txn.get('gig_id')` / `txn.get('artist_id')`.
        # `txn` is a sqlite3.Row, which has NO `.get` -- bracket indexing only,
        # the trap this file warns about in four other places. So this line
        # raised AttributeError, and it sits between the suspension commit and
        # the notices: the venue was suspended and marked `payment_failed`,
        # then nothing told the venue OR the artists, and the exception
        # unwound the whole `for txn in pending` loop to the function-level
        # handler -- aborting that hour's sweep for every other venue too.
        # Latent, never executed: no row in this database has ever reached
        # `payment_failed`, which is exactly why nobody hit it.
        _g_id = txn["gig_id"] if "gig_id" in txn.keys() else None
        _a_id = txn["artist_id"] if "artist_id" in txn.keys() else None
        logger.error(
            f"Txn {txn_id}: FAILED final ({new_attempts}/{MAX_CHARGE_ATTEMPTS}) "
            f"amount={_amount_str} gig_id={_g_id} artist_id={_a_id} "
            f"venue_id={venue_id} reason={reason} — venue suspended"
        )
        _send_charge_failed_email(conn, txn, reason)
        _send_venue_suspended_email(conn, venue_id, reason)
        _notify_venue_charge_failed(conn, txn, venue_id, reason, final=True)
        _notify_admins_of_suspension(conn, txn, venue_id, reason)
        # Freeze, never cancel -- which only works if the acts holding future
        # dates here are told, and told now.
        _warn_artists_on_upcoming_gigs(
            conn, venue_id,
            exclude_gig_id=(txn["gig_id"] if "gig_id" in txn.keys() else None),
            tz=tz)
        # Audit fix (May 2026 part 10): notify the artist when a
        # permanently-failed charge sits under a gig they are booked on.
        # The contract would otherwise be "legally executed" in our DB with
        # no money behind it, and the artist would show up to perform with
        # no warning that the venue's payment had bounced.
        #
        # 2026-11-18: this reached only acts with a `fully_signed` contract,
        # while `_send_charge_failed_email` above emails EVERY act on the
        # gig (fixed earlier the same day -- it used to email nobody). So
        # the email and the activity row disagreed about who gets told: an
        # act with a contract still pending got the mail saying the venue
        # had been suspended and nothing in their feed. Every act gets a
        # row now, and the ones holding a signed contract keep the stronger
        # wording, because for them the obligation is already in force.
        try:
            _gig_id = txn["gig_id"] if "gig_id" in txn.keys() else None
            if _gig_id:
                from backend.services import gig_artists as _ga_f
                _acts_f = _ga_f.taken(_ga_f.slots_on_raw(conn, _gig_id))
                _signed_ids = {
                    (r["artist_id"] if "artist_id" in r.keys() else r[0])
                    for r in conn.execute(
                        "SELECT artist_id FROM gig_contracts WHERE gig_id = ? "
                        "AND status = 'fully_signed'", (_gig_id,)).fetchall()}
                if _acts_f:
                    from backend.db import SessionLocal as _SLp
                    _ndb = _SLp()
                    try:
                        for _slot in _acts_f:
                            _aid = _slot.get("artist_id")
                            if not _aid:
                                continue
                            if _aid in _signed_ids:
                                _msg_f = (
                                    "We could not collect payment from the venue on a gig you have a "
                                    "fully signed contract for. Please reach out to the venue or contact "
                                    "GigsFill support before the gig date — the contract is still in force "
                                    "but the venue's account is suspended.")
                            else:
                                _msg_f = (
                                    "We could not collect payment from the venue on a gig you are booked "
                                    "on, and their account is suspended. Please reach out to the venue or "
                                    "contact GigsFill support before the gig date.")
                            _nsvc.notify_artist_team(
                                _ndb, _aid, "contract_charge_failed",
                                "Venue payment failed on your gig", _msg_f,
                                gig_id=_gig_id)
                        _ndb.commit()
                    finally:
                        _ndb.close()
        except Exception as _ne:
            logger.warning(f"charge-fail notification fan-out failed for txn {txn_id}: {_ne}")
    else:
        # Audit fix (May 2026 part 8): write retry_at in NAIVE UTC to match the
        # scheduler's SELECT (line 134: `AND t.scheduled_process_at <= ?` with
        # `utcnow_naive()`). Previously `datetime.now(tz)` produced a local-time
        # string which the scheduler compared as if it were UTC — retries fired
        # 3-8h early depending on platform timezone offset from UTC.
        retry_at = (utcnow_naive() + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
        conn.execute(
            """UPDATE transactions SET status = 'charge_retry',
               charge_attempts = ?, last_charge_attempt_at = ?,
               charge_failure_reason = ?, scheduled_process_at = ?
               WHERE id = ?""",
            (new_attempts, utcnow_naive().isoformat(), reason, retry_at, txn_id)
        )
        conn.commit()
        logger.error(f"Txn {txn_id}: Charge failed, retry {new_attempts}/{MAX_CHARGE_ATTEMPTS} scheduled for {retry_at} UTC")
        _send_venue_payment_warning(conn, txn, venue_id, new_attempts)
        # Once, on the first failure. Attempt 2 is not news -- nothing has
        # changed and the venue was told yesterday -- and three rows for
        # one declined card is the wall of near-duplicates the Activity
        # Center groups other notifications to avoid.
        _notify_venue_charge_failed(conn, txn, venue_id, reason, final=False)


def scheduler_loop():
    logger.info("[PayoutScheduler] Started background payout scheduler")
    last_swept_hour = None
    last_affiliate_payout_date = None
    while True:
        try:
            tz = get_platform_timezone()
            now = datetime.now(tz)

            # Test Mode removed (Jul 1 2026): the _settle_test_transactions
            # per-minute poll is gone. Every transaction now runs the live
            # Stripe path (guarded by has_stripe_key).

            # Hourly sweep. process_payouts_now()'s SQL gate is `scheduled_process_at <= now`
            # (naive UTC), so calling once per hour honors per-venue local payout times within
            # ~1h regardless of the platform timezone, and also retries any stalled
            # transfers / picks up charge_retry rows. See doc Changelog 2026-05-04 + 2026-05-07.
            if last_swept_hour != now.hour:
                logger.info(f"Running payouts sweep at {now.strftime('%Y-%m-%d %H:%M %Z')}")
                process_payouts_now()
                last_swept_hour = now.hour

            # Quarterly affiliate payouts: Apr 1, Jul 1, Oct 1, Dec 31
            # Auto-runs at 9:00 AM platform time: processes Stripe transfers for eligible
            # affiliates, sends each affiliate a summary email, and emails admin a report.
            _aff_dates = {(4, 1), (7, 1), (10, 1), (12, 31)}
            if ((now.month, now.day) in _aff_dates and
                    now.hour == 9 and now.minute < 2 and
                    last_affiliate_payout_date != now.date()):
                logger.info(f"Running quarterly affiliate payouts for {now.strftime('%Y-%m-%d')}")
                try:
                    # Audit fix (May 2026 part 9c): drop the
                    # send_quarterly_affiliate_reminder call. Its docstring
                    # explicitly states it's meant as a "due today" prompt
                    # to admin BEFORE auto-running, but the scheduler called
                    # it AFTER the payout run, so its WHERE payout_id IS NULL
                    # query only returned below-threshold rollovers. Admin
                    # saw "Payouts Due Today" with $0 eligible after the
                    # payouts had already fired — and was sometimes tempted
                    # to click "Run Quarterly Payouts Now" thinking nothing
                    # had happened (per-payout Stripe idempotency_key
                    # blocked the double-fire but new accruals mid-window
                    # could still slip in). The auto-payout function sends
                    # per-affiliate emails on its own; admin can read
                    # Admin → Affiliates to see what ran.
                    from backend.routes.affiliate import run_quarterly_affiliate_payouts
                    from backend.db import SessionLocal as _SL
                    _aff_db = _SL()
                    try:
                        run_quarterly_affiliate_payouts(_aff_db)
                    finally:
                        _aff_db.close()
                    last_affiliate_payout_date = now.date()
                except Exception as _ae:
                    logger.error(f"Quarterly affiliate payout error: {_ae}")
        except Exception as e:
            logger.error(f"Loop error: {e}")
        time.sleep(60)


_payout_scheduler_started = False

def start_payout_scheduler():
    """Audit fix (May 2026 part 3): no-op if already started, mirroring
    scheduler.start_scheduler. Two concurrent payout threads would
    happily fire the same Stripe charges twice. The systemd-process
    gate was the only defense; this is belt-and-suspenders."""
    global _payout_scheduler_started
    if _payout_scheduler_started:
        logger.warning("[PayoutScheduler] start() called again — ignored, already running")
        return
    _payout_scheduler_started = True
    thread = threading.Thread(target=scheduler_loop, daemon=True, name="PayoutScheduler")
    thread.start()
    logger.info("[PayoutScheduler] Background thread started")


# =====================================================
# EMAIL HELPERS
# =====================================================

def _get_smtp_settings(conn):
    settings = {}
    for row in conn.execute(
        "SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('platform_email', 'platform_email_password', 'platform_smtp_server', 'platform_smtp_port', 'platform_email_from_name')"
    ).fetchall():
        settings[row["setting_key"]] = row["setting_value"]
    return settings

def _render_vars(subject, body, variables):
    """Substitute `{{var}}` AND expand `{{#var}}...{{/var}}` sections.

    2026-11-18. Five places in this module rendered a DB template and only
    ONE of them expanded the section tags -- the rest did a bare
    `str.replace` per variable. Every template this module sends contains
    section tags (all nine of them), so the four other paths were mailing
    the tags themselves:

        {{#artist_type}}  Type  Live Band  {{/artist_type}}

    reached the recipient as literal text, with the row always shown
    whether the variable had a value or not. `artist_payment_sent` is one
    of them: the email telling an artist their money is on its way, which
    gained those two rows on 2026-11-15 and has carried the broken markup
    since. `venue_ach_processing`, `artist_payout_pending_settlement` and
    both halves of `transfer_failed_*` were the others.

    A section renders when its variable is truthy and not the string
    "None"; `str(None)` is what a missing DB column substitutes to, and it
    is not a value.
    """
    import re as _re

    # A TBD value eats the "$" its template wrote, BEFORE substitution --
    # afterwards there is no placeholder left to find (2026-11-20). One
    # definition, in email_service, shared by all three renderers.
    try:
        from backend.email_service import strip_dollar_before_tbd as _sdbt
        subject = _sdbt(subject, variables)
        body = _sdbt(body, variables)
    except Exception:          # pragma: no cover - import cycle safety
        pass

    for k, v in variables.items():
        token = "{{" + k + "}}"
        subject = subject.replace(token, str(v))
        body = body.replace(token, str(v))

    def _section(m):
        key, inner = m.group(1), m.group(2)
        val = variables.get(key, "")
        return inner if val and str(val).strip() not in ("", "None") else ""

    body = _re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _section, body,
                   flags=_re.DOTALL)
    subject = _re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _section, subject,
                      flags=_re.DOTALL)
    return subject, body


def _carries_its_own_shell(html_body):
    """True when this body is already a complete branded email.

    Every template in `email_templates.py` opens with the full
    `<table role="presentation">` layout: logo, white card, footer. The
    fallbacks in this module are `<p>` fragments that NEED the shell
    `_send_html_email` adds.

    Getting this wrong is visible: stacking the shell on a template gives
    the recipient two headers and two cards. That is what the five
    templates this module already sent were doing -- `transfer_failed_artist`,
    `transfer_failed_venue`, `artist_payment_sent`, `venue_ach_processing`
    and `artist_payout_pending_settlement`. `EmailService`, which sends
    the other ~80 templates, attaches the body with no wrapper at all;
    this is how this module agrees with it.
    """
    return (html_body or "").lstrip()[:200].lower().startswith(
        ("<!doctype", "<html", "<table"))


def _send_html_email(settings, to_email, subject, html_body, template_key=None):
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    from email.utils import formataddr

    from_email = settings.get("platform_email", "")
    from_name  = settings.get("platform_email_from_name", "GigsFill")
    email_pass = settings.get("platform_email_password", "")
    smtp_server = settings.get("platform_smtp_server", "")
    smtp_port = int(settings.get("platform_smtp_port", "587"))
    # 2026-11-15: transport-aware, like email_service.py:440 and
    # scheduler.py:332. This path sends through
    # email_service._smtp_send, which uses the Zoho Mail HTTPS API
    # (OAuth from .env) and never reads this password -- so
    # requiring it here meant a blank `platform_email_password`,
    # which is the correct production state, skipped the send and
    # logged one INFO line. See the 2026-10-13/14 outage.
    if not from_email or (_needs_pw() and not email_pass):
        return

    if _carries_its_own_shell(html_body):
        # A rendered template. It has its own logo, card and footer, so
        # wrapping it below would give the recipient two of each.
        styled = html_body
    else:
        styled = f"""<!DOCTYPE html><html><body style="margin:0;padding:0;background:#f8f9fa;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
    <div style="max-width:600px;margin:20px auto;background:#ffffff;border-radius:8px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.1);">
    <div style="background:#1a1f2e;padding:24px;text-align:center;"><span style="color:#fff;font-size:20px;font-weight:700;letter-spacing:4px;">GIGSFILL</span></div>
    <div style="padding:32px 24px;font-size:14px;color:#333;line-height:1.6;">{html_body}</div>
    </div></body></html>"""

    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = formataddr((from_name, from_email))
    msg['To'] = to_email
    msg.attach(MIMEText(styled, 'html'))
    # Shared transport — production sends go over the Zoho Mail HTTPS API
    # because DigitalOcean blocks outbound SMTP from this droplet. The
    # connection-leak guard the old inline SMTP code needed (May 2026
    # audit part 5: quit() in a finally, so a failed sendmail didn't leave
    # half-open sockets across a long scheduler run) now lives inside
    # _smtp_send's context managers.
    try:
        from backend.email_service import _smtp_send
        # `template_key` files the `email_log` row under the template the
        # body came from. Every user-facing sender in this module renders
        # through `_render_template` and so knows its key; only
        # `_send_admin_alert` passes none, because it mails the operator
        # and is not rendered from a template at all.
        _smtp_send(smtp_server, smtp_port, from_email, email_pass, msg,
                   template_key=template_key)
    except Exception as e:
        logger.error(f"Email send error for {to_email}: {e}")

def _get_entity_emails(conn, entity_type, entity_id):
    if entity_type == 'venue':
        return [r["email"] for r in conn.execute("""
            SELECT u.email FROM users u JOIN venues v ON v.user_id = u.id WHERE v.id = ?
            UNION SELECT u.email FROM users u JOIN entity_users eu ON u.id = eu.user_id
            WHERE eu.entity_type = 'venue' AND eu.entity_id = ?
        """, (entity_id, entity_id)).fetchall()]
    else:
        return [r["email"] for r in conn.execute("""
            SELECT u.email FROM users u JOIN artists a ON a.user_id = u.id WHERE a.id = ?
            UNION SELECT u.email FROM users u JOIN entity_users eu ON u.id = eu.user_id
            WHERE eu.entity_type = 'artist' AND eu.entity_id = ?
        """, (entity_id, entity_id)).fetchall()]


def _get_admin_emails(conn):
    """Get admin alert email — uses admin_alert_email setting, falls back to is_admin users"""
    try:
        row = conn.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'admin_alert_email'"
        ).fetchone()
        if row and row["setting_value"] and row["setting_value"].strip():
            return [row["setting_value"].strip()]
    except Exception:
        pass
    # is_admin is stored as TEXT ('true'/'false') on some legacy rows,
    # INTEGER (1/0) on newer rows. Normalize both here so the admin
    # alert list is complete regardless of value shape.
    return [r["email"] for r in conn.execute(
        "SELECT email FROM users WHERE LOWER(COALESCE(CAST(is_admin AS TEXT), 'false')) IN ('true', '1') AND email IS NOT NULL"
    ).fetchall()]


def _pref_enabled(conn, entity_type, entity_id, notification_type):
    """Check email_preferences for an entity. Returns True if enabled (or no row = default True)."""
    try:
        if entity_type == 'venue':
            user_row = conn.execute(
                "SELECT user_id FROM venues WHERE id = ?", (entity_id,)
            ).fetchone()
        else:
            user_row = conn.execute(
                "SELECT user_id FROM artists WHERE id = ?", (entity_id,)
            ).fetchone()
        if not user_row:
            return True
        user_id = user_row["user_id"]
        pref = conn.execute(
            "SELECT enabled FROM email_preferences WHERE user_id = ? AND notification_type = ?",
            (user_id, notification_type)
        ).fetchone()
        if pref is None:
            return True  # no row = default enabled
        return bool(pref["enabled"])
    except Exception:
        return True  # fail open


def _send_admin_alert(conn, subject, html_body):
    """Send an alert email to all admin users"""
    try:
        settings = _get_smtp_settings(conn)
        admin_emails = _get_admin_emails(conn)
        if not admin_emails:
            logger.error(f"ADMIN ALERT (no admin emails configured): {subject}")
            return
        for email in admin_emails:
            _send_html_email(settings, email, f"🚨 GigsFill Admin Alert: {subject}", html_body)
        logger.info(f"Admin alert sent to {len(admin_emails)} admin(s): {subject}")
    except Exception as e:
        logger.error(f"Failed to send admin alert: {e}")


def _format_time_12h(time_str):
    """Convert 24h time string (e.g. '19:00') to 12h format (e.g. '7:00 PM')"""
    if not time_str:
        return ''
    try:
        h, m = time_str.strip()[:5].split(':')
        h = int(h)
        suffix = 'AM' if h < 12 else 'PM'
        h = h % 12 or 12
        return f"{h}:{m} {suffix}"
    except:
        return time_str


def _payout_context(conn, gig_id):
    """Gig date + venue name for an artist payout, as (description_tail, metadata).

    2026-09-29. Transfers have **no** `statement_descriptor` field — a
    Transfer moves money between Stripe balances and is never itself a bank
    transaction. What the artist's bank shows comes from the Payout
    (balance -> bank), which Stripe schedules and labels for Express
    accounts and which batches several transfers together, so per-gig text
    can't reach a bank statement even in principle.

    Description and metadata DO surface in the artist's Stripe Express
    dashboard, so that's where the gig detail goes. See
    backend/services/statement_descriptor.py for the venue-side story.

    Best-effort: a failed lookup returns empty and the caller keeps its
    original description.
    """
    try:
        row = conn.execute(
            """SELECT g.date, v.venue_name
               FROM gigs g JOIN venues v ON v.id = g.venue_id
               WHERE g.id = ?""",
            (gig_id,)
        ).fetchone()
        if not row:
            return "", {}
        gig_date = str(row["date"] or "")[:10]
        venue_name = str(row["venue_name"] or "").strip()
        tail = " — ".join(x for x in (venue_name, gig_date) if x)
        meta = {}
        if gig_date:
            meta["gig_date"] = gig_date
        if venue_name:
            meta["venue_name"] = venue_name[:200]
        return (f" — {tail}" if tail else ""), meta
    except Exception:
        return "", {}


def _get_gig_summary(conn, txn):
    """Get a formatted summary of a transaction's gig details for emails"""
    gig = conn.execute("""
        SELECT g.date, g.id, v.venue_name
        FROM gigs g
        JOIN venues v ON g.venue_id = v.id
        WHERE g.id = ?
    """, (txn["gig_id"],)).fetchone()
    if not gig:
        return f"Gig #{txn['gig_id']}"

    # Get artist from transaction's artist_id (correct for slot-based gigs)
    artist_name = "Unknown Artist"
    if txn["artist_id"]:
        a = conn.execute("SELECT name FROM artists WHERE id = ?", (txn["artist_id"],)).fetchone()
        if a:
            artist_name = a["name"]

    # Get slot time if available — sqlite3.Row supports `in keys()` /
    # bracket indexing but not .get(). The txn passed in may or may not
    # have artist_id (depending on the SELECT that produced it), so guard
    # against missing column AND null value.
    time_part = ""
    _has_artist_id = ("artist_id" in txn.keys()) and txn["artist_id"]
    if _has_artist_id:
        slot = conn.execute("""
            SELECT start_time, end_time FROM gig_slots
            WHERE gig_id = ? AND artist_id = ?
            ORDER BY id DESC LIMIT 1
        """, (txn["gig_id"], txn["artist_id"])).fetchone()
        if slot:
            start = _format_time_12h(slot["start_time"])
            end = _format_time_12h(slot["end_time"])
            if start and end:
                time_part = f" at {start}–{end}"

    return f"Gig #{gig['id']} — {artist_name} at {gig['venue_name']} on {gig['date']}{time_part}"


def _send_payout_email(conn, txn):
    try:
        # PROD INCIDENT FIX (May 10 2026): the old query joined artists on
        # `a.user_id = txn.to_user_id`. When one user owns multiple artists
        # (e.g. both "Fridays Past" and "Fifty Proof" belong to the same
        # user), the LEFT JOIN matched BOTH artist rows and returned just
        # the first one — so the payout email to Fifty Proof was
        # addressed "Hi Fridays Past" with slot 1's time.
        # Fix: resolve the artist by the txn's own artist_id, which is
        # always the correct payee. Fall back to user_id only if the txn
        # is a legacy row without artist_id set.
        _txn_artist_id = txn["artist_id"] if "artist_id" in txn.keys() else None
        if _txn_artist_id:
            gig_info = conn.execute("""
                SELECT g.date, g.pay, v.venue_name, a.name as artist_name, a.id as artist_id
                FROM gigs g JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.id = ?
                WHERE g.id = ?
            """, (_txn_artist_id, txn["gig_id"])).fetchone()
        else:
            gig_info = conn.execute("""
                SELECT g.date, g.pay, v.venue_name, a.name as artist_name, a.id as artist_id
                FROM gigs g JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.user_id = ?
                WHERE g.id = ?
            """, (txn["to_user_id"], txn["gig_id"])).fetchone()
        if not gig_info:
            return

        settings = _get_smtp_settings(conn)
        amount = txn["amount_cents"] or txn["artist_payout_cents"]
        payout = txn["artist_payout_cents"]
        fee = amount - payout

        tmpl = conn.execute(
            "SELECT subject, body FROM email_templates WHERE template_key = 'artist_payment_sent'"
        ).fetchone()
        if not tmpl:
            # Fallback: send simple email. Audit fix (May 2026 part 5):
            # escape interpolated values to prevent HTML breakage / XSS-shape.
            _vname = _esc(gig_info['venue_name'])
            _aname = _esc(gig_info['artist_name'] or 'there')
            _gdate = _esc(gig_info['date'])
            emails = _get_entity_emails(conn, 'artist', gig_info["artist_id"])
            for email in emails:
                _send_html_email(settings, email,
                    f"You've been paid for your gig at {gig_info['venue_name']}!",
                    f"""<p>Hi {_aname},</p>
                    <p>Great news! Payment for your gig at <strong>{_vname}</strong>
                    on <strong>{_gdate}</strong> has been processed.</p>
                    <p style="font-size:18px;font-weight:700;color:#10b981;">Payout: ${payout/100:.2f}</p>
                    <p>The funds will appear in your connected Stripe account shortly.</p>
                    <p>— The GigsFill Team</p>""",
                    template_key='artist_payment_sent')
            return

        # Door-deal aware {pay} line. The template renders "Gig Pay: ${{pay}}",
        # so for flat slots {pay} = "60.00", door slots = "50.00 guarantee + 20% of door".
        # For SETTLED door slots the actual door share is also included in parens
        # (matches the venue-side website format), so the artist sees the split
        # amount alongside the deal terms: "10.00 guarantee + 50% of door ($2.50)".
        # `payout_amount` stays as the actual Stripe-transferred amount.
        _door_row = None
        if _txn_artist_id:
            _door_row = conn.execute("""
                SELECT pay, deal_type, door_pct, guarantee_cents,
                       door_receipts_cents, settled_at
                FROM gig_slots
                WHERE gig_id = ? AND artist_id = ?
                ORDER BY slot_number ASC LIMIT 1
            """, (txn["gig_id"], _txn_artist_id)).fetchone()
        if _door_row and (_door_row["deal_type"] or "").lower() == "door":
            from backend.services.email_dispatch import format_slot_pay_summary as _fpa
            _pay_str = _fpa(dict(_door_row), fallback_pay=amount/100)
            # If door slot has been settled, append the actual door share $ in parens.
            _settled = _door_row["settled_at"] if "settled_at" in _door_row.keys() else None
            _receipts_c = _door_row["door_receipts_cents"] if "door_receipts_cents" in _door_row.keys() else None
            if _settled and _receipts_c is not None:
                try:
                    _pct = int(_door_row["door_pct"] or 0)
                    _share_cents = (int(_receipts_c) * _pct) // 100
                    _pay_str = f"{_pay_str} (${_share_cents/100:,.2f})"
                except Exception:
                    pass
        else:
            _pay_str = f"{amount/100:.2f}"

        # Audit fix (May 2026 part 5): escape user-controlled fields before
        # substitution. venue_name / artist_name come from DB and used to
        # land raw into the HTML body via `replace("{{venue_name}}", str(v))`.
        variables = {
            # Act type + lineup, like every other gig email (2026-11-15).
            # priced per lineup it is also WHY this figure is this figure.
            **_gp.email_lineup_vars(conn, txn["gig_id"], artist_id=txn["artist_id"]),
            'artist_name': _esc(gig_info['artist_name'] or 'Artist'),
            'venue_name': _esc(gig_info['venue_name']),
            'date': format_email_date(gig_info['date']),
            'pay': _pay_str,
            'artist_fee': f"{fee/100:.2f}",
            # The whole row, not just the number: at a 0% artist fee the line
            # "Platform Fee $0.00" announces a deduction that does not exist.
            # Email templates have no conditionals, so the sender decides.
            'fee_row': ('' if (fee or 0) <= 0 else
                        '<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">'
                        'Platform Fee</td>'
                        '<td style="padding: 6px 0; font-size: 14px; color: #111827; '
                        f'font-weight: 500;">${fee/100:.2f}</td></tr>'),
            'payout_amount': f"{payout/100:.2f}",
            # gig_info is a sqlite3.Row, not a dict — bracket-index with
            # explicit fallback. Check keys() to tolerate either schema.
            'slot_times': _compute_slot_times_sqlite(conn, txn["gig_id"], artist_id=(gig_info["artist_id"] if "artist_id" in gig_info.keys() else None)),
        }
        # The artist's half of the ask, on the email that tells them the
        # money is on its way (2026-11-18). Same reasoning as the venue
        # side in _send_venue_charged_email: this is the moment the night
        # is finished, and it used to be asked hours earlier in an email
        # of its own.
        # `_v_row` is initialised OUTSIDE the try: it is read again after
        # the send, and if the lookup below raised it would be unbound
        # there -- turning a failed review ask into a NameError logged
        # after the payment email had already gone out.
        _v_row = None
        _ra_pending, _ra_buttons = [], ""
        try:
            from backend.routes import review_links as _rl
            _v_row = conn.execute("SELECT venue_id FROM gigs WHERE id = ?",
                                  (txn["gig_id"],)).fetchone()
            _au_row = conn.execute("SELECT user_id FROM artists WHERE id = ?",
                                   (gig_info["artist_id"],)).fetchone()
            if _v_row:
                _ra_pending = _rl.pending_artist_review(
                    conn, txn["gig_id"], _v_row[0], gig_info["artist_id"],
                    _au_row[0] if _au_row else None,
                    venue_name=gig_info["venue_name"])
                _ra_buttons = _rl.rate_buttons_html(
                    [(n, u) for _k, n, u in _ra_pending],
                    heading="How was the venue? Your review helps other artists.")
        except Exception as _rae:
            logger.warning(f"artist review ask failed for txn {txn['id']}: {_rae}")
        variables["review_buttons"] = _ra_buttons

        subject, body = _render_vars(tmpl["subject"], tmpl["body"], variables)

        _delivered = False
        if _pref_enabled(conn, 'artist', gig_info["artist_id"], 'artist_payment_sent'):
            emails = _get_entity_emails(conn, 'artist', gig_info["artist_id"])
            for email in emails:
                _send_html_email(settings, email, subject, body,
                    template_key='artist_payment_sent')
                _delivered = True

        logger.info(f"Payout email sent for txn {txn['id']}")

        # The text message that goes with it (2026-11-18). "Payment
        # Received" has had a Text toggle in the profile UI since SMS
        # shipped, but this module sends over its own transport and never
        # touches EmailService -- the only place `_dispatch_sms` is called
        # from -- so the template had no sender at all. Plain values, not
        # the `_esc`'d ones above: an SMS is not HTML.
        #
        # Gated on `_delivered`, i.e. on the EMAIL preference, which is how
        # EmailService already behaves: it returns before its own SMS
        # dispatch when the email type is switched off. Text is a companion
        # to the email everywhere, not an alternative to it.
        if _delivered:
            try:
                from backend.db import SessionLocal as _SLsms
                from backend.sms_service import (notify_entity as _sms_notify,
                                                 sms_short_date as _sms_date)
                _sdb = _SLsms()
                try:
                    _sms_notify(_sdb, 'artist', gig_info["artist_id"],
                                'artist_payment_sent', {
                                    'payout_amount': f"{payout/100:.2f}",
                                    'venue_name': gig_info["venue_name"] or '',
                                    'date': _sms_date(gig_info["date"]),
                                })
                finally:
                    _sdb.close()
            except Exception as _se:
                logger.warning(f"payout SMS dispatch failed for txn {txn['id']}: {_se}")

        if _delivered and _ra_pending and _v_row:
            try:
                from backend.routes import review_links as _rl2
                _rl2.record_asked(conn, txn["gig_id"], _v_row[0],
                                  [k for k, _n, _u in _ra_pending])
                logger.info(f"Artist review ask carried by the payout email for gig "
                            f"{txn['gig_id']} artist {gig_info['artist_id']}")
            except Exception as _rae2:
                logger.warning(f"recording artist review ask failed: {_rae2}")
    except Exception as e:
        logger.error(f"Payout email error: {e}")


def _render_template(conn, template_key, variables, fallback_subject, fallback_body):
    """Render the admin-editable template `template_key`, or the fallback.

    The owner's rule (2026-11-19) is that every communication to a user is
    a template in `email_templates.py`, so admin can read what GigsFill
    actually says to people. Every user-facing sender in this module goes
    through here; `_send_admin_alert` does not, because it mails the
    operator, who is the person reading that file.

    The fallback is NOT dead code. `email_templates` is empty until
    `_populate_email_templates` has run on a fresh database, so a
    first-boot send lands here. It renders through `_render_vars` too, so
    one variable dict serves the template and its fallback.

    2026-11-19: a row whose subject or body an admin has CLEARED now falls
    back as well. It used to take `row[0] if row else fallback`, so an
    emptied template mailed a blank page -- the one editing mistake an
    admin is most likely to make, on emails nobody would notice were
    empty until an artist asked why they got nothing.
    """
    try:
        row = conn.execute(
            "SELECT subject, body FROM email_templates WHERE template_key = ? LIMIT 1",
            (template_key,)
        ).fetchone()
        if row and (row[0] or "").strip() and (row[1] or "").strip():
            return _render_vars(row[0], row[1], variables)
        logger.info("email template '%s' is missing or blank — using fallback",
                    template_key)
    except Exception as err:
        logger.warning("email template '%s' unreadable (%s) — using fallback",
                       template_key, err)
    return _render_vars(fallback_subject, fallback_body, variables)


def _record_ach_processing_activity(conn, txn, venue_id):
    """An Activity Center row when a bank debit starts clearing.

    This was `_send_venue_ach_processing_email`, which also sent the venue
    a "Bank payment started" email and a matching text. 2026-11-21, the
    owner: *"venue got two emails, only need the final payment processed
    one... erase 1, so it doesn't send."*

    The email and the SMS are gone; the activity row is NOT, and that is
    deliberate for the reason the old comment gave: an activity row is the
    record of what happened to this venue's money, not a message they
    subscribed to. It is also now the only thing standing in the days-long
    gap between an ACH debit starting and clearing.
    """
    try:
        info = conn.execute("""
            SELECT g.id as gig_id, g.date, v.id as vid, v.venue_name
            FROM gigs g JOIN venues v ON g.venue_id = v.id
            WHERE g.id = ?
        """, (txn["gig_id"],)).fetchone()
        if not info:
            return
        # `_ga` was imported inside the email block this function used to
        # have; removing the email took the import with it and left these
        # two lines referencing a name that no longer existed. Caught by
        # `tests/test_no_undefined_names.py` -- a NameError here would have
        # cost the venue its only in-app notice that a bank debit started.
        from backend.services import gig_artists as _ga
        _ach_slots = _ga.slots_on_raw(conn, txn["gig_id"])
        _ach_names = _ga.name_list(_ach_slots) or "the artist"
        _ach_total = (txn["venue_charge_cents"] or 0) / 100
        try:
            from backend.db import SessionLocal as _SLvn
            from backend.services.notification_service import create_notification as _cn
            from backend.utils import get_all_entity_users as _gaeu
            _ndb = _SLvn()
            try:
                # 2026-11-21, the owner: *"change wording so venue user
                # knows its in process, funds removed from account in 2-4
                # days or whatever"* -- said after checking his bank
                # statement for a debit our own notification had called
                # already charged.
                #
                # The old sentence said bank payments "take a few business
                # days to clear", which answers when the ARTIST is paid. It
                # never said when the VENUE's account is debited, so a venue
                # reading it had no idea whether to expect the money gone
                # today or next week. The window comes from
                # `ach.SETTLEMENT_WINDOW` so the figure is stated once.
                from backend.services import ach as _ach_copy
                _msg = (f"{_ach_copy.debit_timing_sentence(f'${_ach_total:,.2f}')} "
                        f"This is for the {format_email_date(info['date'])} "
                        f"gig, and {_ach_names} is paid once it clears.")
                for _u in _gaeu(_ndb, "venue", venue_id):
                    _cn(_ndb, _u["user_id"], "payment_processing",
                        "Bank payment in process", _msg,
                        gig_id=txn["gig_id"], venue_id=venue_id,
                        entity_type="venue", entity_id=venue_id)
                _ndb.commit()
            finally:
                _ndb.close()
        except Exception as _vne:
            logger.warning(f"ACH processing notification failed for txn {txn['id']}: {_vne}")
    except Exception as e:
        logger.error(f"ACH processing activity error: {e}")
def _notify_artists_payout_pending(conn, parent_txn_id):
    """Tell each artist on an ACH-funded gig that their payout is waiting.

    2026-09-29 (ACH). Artists are told they're paid the day after the gig.
    When a venue pays by bank that's no longer true, and silence reads as a
    missing payment. This says the money is confirmed, explains the delay,
    and promises a second email when it actually sends.
    """
    try:
        children = conn.execute("""
            SELECT t.id, t.artist_id, t.artist_payout_cents, t.gig_id,
                   g.date, v.venue_name, a.name as artist_name
            FROM transactions t
            JOIN gigs g ON g.id = t.gig_id
            JOIN venues v ON v.id = g.venue_id
            LEFT JOIN artists a ON a.id = t.artist_id
            WHERE t.parent_transaction_id = ?
              AND t.transaction_type = 'artist_payout'
              AND t.status IN ('scheduled', 'pending_transfer')
        """, (parent_txn_id,)).fetchall()
        if not children:
            return
        settings = _get_smtp_settings(conn)
        for child in children:
            if not child["artist_id"]:
                continue
            variables = {
                # Act type + lineup, like every other gig email (2026-11-15).
                # priced per lineup it is also WHY this figure is this figure.
                **_gp.email_lineup_vars(conn, child["gig_id"], artist_id=child["artist_id"]),
                "artist_name": _esc(child["artist_name"] or "there"),
                "venue_name": _esc(child["venue_name"] or ""),
                "date": child["date"] or "",
                "payout": f"{(child['artist_payout_cents'] or 0) / 100:.2f}",
            }

            # Rate Venue, on this email too.
            #
            # 2026-11-21, the owner: *"then, on the artist emails saying
            # payment is on the way, let's add the Rate Venue button in
            # here too!"*
            #
            # `artist_payment_sent` has carried the ask since 2026-11-18;
            # this one -- the ACH "payout is on its way" notice -- did not,
            # and for an act paid by a bank-transfer venue it arrives days
            # earlier. The gig has ended by definition (it is being paid),
            # which is the rule `pending_artist_review` enforces anyway.
            #
            # Asked once, not twice: `pending_artist_review` skips a key
            # already in `gig_email_log`, so whichever of the two emails
            # goes out first carries the ask and the other does not.
            _pa_buttons = ""
            try:
                from backend.routes import review_links as _rl_pa
                _pv_row = conn.execute(
                    "SELECT venue_id FROM gigs WHERE id = ?",
                    (child["gig_id"],)).fetchone()
                _pau_row = conn.execute(
                    "SELECT user_id FROM artists WHERE id = ?",
                    (child["artist_id"],)).fetchone()
                if _pv_row:
                    _pa_pending = _rl_pa.pending_artist_review(
                        conn, child["gig_id"], _pv_row[0], child["artist_id"],
                        _pau_row[0] if _pau_row else None,
                        venue_name=child["venue_name"])
                    _pa_buttons = _rl_pa.rate_buttons_html(
                        [(n, u) for _k, n, u in _pa_pending],
                        heading="How was the venue? Your review helps other artists.")
            except Exception as _pae:
                logger.warning(
                    f"artist review ask failed for pending payout {child['id']}: {_pae}")
            variables["review_buttons"] = _pa_buttons
            # The body's "View Calendar" button carries the act: the
            # artist calendar reads `artist_id` off the query string and,
            # finding none, alerts "No artist selected" and aborts before
            # painting (2026-12-05). A bare link there was a dead end.
            variables["artist_id"] = int(child["artist_id"])

            subject, body = _render_template(
                conn, "artist_payout_pending_settlement", variables,
                f"Payout scheduled - {variables['venue_name']} gig on {variables['date']}",
                f"<p>Your ${variables['payout']} payout is confirmed. This venue paid by "
                f"bank transfer, which takes a few business days to clear — we'll send "
                f"your payout automatically as soon as it does.</p>",
            )
            if _pref_enabled(conn, 'artist', child["artist_id"], 'artist_payment_sent'):
                for email in _get_entity_emails(conn, 'artist', child["artist_id"]):
                    _send_html_email(settings, email, subject, body,
                        template_key='artist_payout_pending_settlement')
            _create_artist_payout_notification(conn, child)
        logger.info(f"ACH pending-payout notices sent for parent txn {parent_txn_id}")
    except Exception as e:
        logger.error(f"ACH pending-payout notify error: {e}")


def _create_artist_payout_notification(conn, child):
    """In-app notification mirroring the ACH pending-payout email.

    Opens its own SessionLocal because `create_notification` takes a
    SQLAlchemy session while the scheduler runs on a raw DBAPI connection.
    Same pattern as the transferred -> paid notification above, and it uses
    `get_all_entity_users` so multi-user artist accounts all get it.
    """
    try:
        from backend.db import SessionLocal as _SL
        _ndb = _SL()
        try:
            message = (
                f"Your ${(child['artist_payout_cents'] or 0) / 100:.2f} payout for the "
                f"{child['venue_name']} gig is confirmed. The venue paid by bank "
                f"transfer, so it will send as soon as that clears."
            )
            _nsvc.notify_artist_team(
                _ndb, child["artist_id"], "artist_payout_pending",
                "Payout scheduled", message, gig_id=child["gig_id"])
            _ndb.commit()
        finally:
            _ndb.close()
    except Exception as e:
        logger.warning(f"ACH pending-payout notification skipped: {e}")


def _send_venue_charged_email(conn, txn, venue_id, via_ach=False):
    """Notify venue the money moved — uses the venue_payment_charged template.

    `via_ach=True` is the bank-debit settlement, called from the
    `payment_intent.succeeded` webhook (2026-11-18). A card charge is
    synchronous, so this used to be the only settlement path and could
    assume "your card has been charged"; an ACH debit settles days later
    and **nothing was sent at all** when it did — even though
    `venue_ach_processing` had promised *"We'll email you again once it
    clears."* That silence also swallowed the venue's review ask, because
    the ask rides this email and the sweep's backstop window is the gig's
    own 7 days: an ACH clearing on day 8 meant nobody was ever asked.
    """
    try:
        # GO-LIVE AUDIT FIX (May 13 2026): see _send_payout_email for the
        # full incident write-up. Resolve artist by txn.artist_id (the
        # correct payee), not by user_id which fans out across multi-artist
        # users and surfaces the wrong artist name in the venue's email.
        # The multi-slot path below already does this correctly; this
        # single-slot lookup was the laggard.
        _txn_artist_id = txn["artist_id"] if "artist_id" in txn.keys() else None
        if _txn_artist_id:
            gig_info = conn.execute("""
                SELECT g.id as gig_id, g.date, g.pay, v.id as vid, v.venue_name,
                       a.name as artist_name
                FROM gigs g JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.id = ?
                WHERE g.id = ?
            """, (_txn_artist_id, txn["gig_id"])).fetchone()
        else:
            # Legacy fallback for rows without artist_id (very old data)
            gig_info = conn.execute("""
                SELECT g.id as gig_id, g.date, g.pay, v.id as vid, v.venue_name,
                       a.name as artist_name
                FROM gigs g JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.user_id = ?
                WHERE g.id = ?
            """, (txn["to_user_id"], txn["gig_id"])).fetchone()
        if not gig_info:
            return

        settings = _get_smtp_settings(conn)

        # Load template from DB
        tmpl_row = conn.execute(
            "SELECT subject, body FROM email_templates WHERE template_key = 'venue_payment_charged' LIMIT 1"
        ).fetchone()
        if tmpl_row:
            tmpl = {"subject": tmpl_row[0], "body": tmpl_row[1]}
        else:
            # Fallback subject/body if template missing
            tmpl = {
                "subject": f"Payment processed — {gig_info['artist_name'] or 'Artist'} gig on {gig_info['date']}",
                "body": f"<p>Your card was charged ${txn['venue_charge_cents']/100:.2f} for {gig_info['artist_name'] or 'the artist'}'s gig on {gig_info['date']}.</p>"
            }

        pay = txn["amount_cents"] / 100
        venue_fee = (txn["venue_charge_cents"] - txn["amount_cents"]) / 100
        total_charged = txn["venue_charge_cents"] / 100

        # Door-deal aware {pay} line on the venue charge email (mirror of
        # the artist payment email above). Looks up the slot's deal_type
        # and renders "$50 guarantee + 20% of door" if applicable.
        _vpc_door_row = None
        if txn["artist_id"]:
            _vpc_door_row = conn.execute("""
                SELECT pay, deal_type, door_pct, guarantee_cents
                FROM gig_slots
                WHERE gig_id = ? AND artist_id = ?
                ORDER BY slot_number ASC LIMIT 1
            """, (txn["gig_id"], txn["artist_id"])).fetchone()
        if _vpc_door_row and (_vpc_door_row["deal_type"] or "").lower() == "door":
            from backend.services.email_dispatch import format_slot_pay_summary as _fpa
            _vpc_pay_str = _fpa(dict(_vpc_door_row), fallback_pay=pay)
        else:
            _vpc_pay_str = f"{pay:.2f}"

        # Build artist list for multi-slot gigs
        artist_name = gig_info["artist_name"] or "Artist"
        # sqlite3.Row uses bracket indexing, not .get(). Check key
        # existence first since some SELECTs may not project transaction_type.
        _txn_type = txn["transaction_type"] if "transaction_type" in txn.keys() else None
        if _txn_type == "venue_charge":
            # Get all artists paid in this charge
            payout_rows = conn.execute("""
                SELECT a.name FROM transactions t
                JOIN artists a ON a.id = t.artist_id
                WHERE t.parent_transaction_id = ? AND t.transaction_type = 'artist_payout'
            """, (txn["id"],)).fetchall()
            if payout_rows:
                artist_name = ", ".join(r["name"] for r in payout_rows)
        elif txn["artist_id"]:
            a_row = conn.execute("SELECT name FROM artists WHERE id = ?", (txn["artist_id"],)).fetchone()
            if a_row:
                artist_name = a_row["name"]

        # The review ask, on the email that says the money moved
        # (2026-11-18). It used to be its own email on its own clock --
        # 12h after the gig ended, which is ~7h BEFORE this charge fires.
        # One signed token per act, so a link opens on the right artist.
        # The gig_email_log rows are written only AFTER a successful send
        # (below), so a transport failure leaves the sweep free to retry.
        #
        # Computed BEFORE the per-act block, because that is where the
        # links now go. 2026-11-21, the owner: *"let's remove the Rate
        # Fridays Past button, and instead put the Rate Fridays Past in
        # the Slot area."* `_rv_buttons` is still built: other templates
        # carry `{{review_buttons}}`, and a variable this sender stops
        # supplying would reach an inbox as literal text.
        _rv_pending, _rv_buttons = [], ""
        _rv_urls = {}
        try:
            from backend.routes import review_links as _rl
            _vu_row = conn.execute("SELECT user_id FROM venues WHERE id = ?",
                                   (venue_id,)).fetchone()
            _rv_pending = _rl.pending_venue_reviews(
                conn, txn["gig_id"], venue_id,
                _vu_row[0] if _vu_row else None)
            _rv_buttons = _rl.rate_buttons_html(
                [(n, u) for _k, n, u in _rv_pending],
                heading="The night is settled — how did they do?")
            # artist_id -> url. The key is `venue_review_request:<id>`,
            # which `pending_venue_reviews` builds and `_already_asked`
            # reads; parsed here rather than changing that function's
            # return shape, which three other callers depend on.
            for _k, _n, _u in _rv_pending:
                try:
                    _rv_urls[int(str(_k).rsplit(":", 1)[1])] = _u
                except (ValueError, IndexError):
                    continue
        except Exception as _rve:
            logger.warning(f"venue review ask failed for txn {txn['id']}: {_rve}")

        # Who got what on this one charge (2026-11-18). A multi-act night is
        # ONE venue_charge row with one artist_payout child per act, so the
        # {{pay}} line above is the COMBINED figure -- right as a total,
        # useless as a receipt. This block breaks it out per act. Built with
        # every name html.escape()'d inside; this function substitutes
        # without escaping (it pre-escapes via _esc), so it passes through.
        _artists_block = ""
        _artists_notified = "The artist has been notified."
        # "A and B", for the text message and the in-app notification
        # below, where the email's comma-joined `artist_name` reads as a
        # list and this reads as a sentence. Falls back to it if the slot
        # lookup fails.
        _act_names = artist_name
        try:
            from backend.services import gig_artists as _ga
            _paid_cents = {}
            if _txn_type == "venue_charge":
                for _pr in conn.execute(
                    "SELECT artist_id, amount_cents FROM transactions "
                    "WHERE parent_transaction_id = ? AND transaction_type = 'artist_payout'",
                    (txn["id"],)
                ).fetchall():
                    _paid_cents[_pr[0]] = _pr[1]
            elif txn["artist_id"]:
                _paid_cents[txn["artist_id"]] = txn["amount_cents"]
            _vpc_slots = _ga.slots_on_raw(conn, txn["gig_id"])
            for _vs in _vpc_slots:
                _c = _paid_cents.get(_vs.get("artist_id"))
                if _c is not None:
                    _vs["note_text"] = f"${_c / 100:,.2f}"
                # The Rate Artist link, in the row of the act it rates.
                _ru = _rv_urls.get(_vs.get("artist_id"))
                if _ru:
                    _vs["rate_url"] = _ru
            _artists_block = _ga.artists_block(
                _vpc_slots, heading="Who played, and what each was paid")
            _act_names = _ga.name_list(_vpc_slots) or artist_name
            _n_acts = len([_s for _s in _vpc_slots if not _s.get("is_open")])
            if _n_acts == 2:
                _artists_notified = "Both artists have been notified."
            elif _n_acts > 2:
                _artists_notified = f"All {_n_acts} artists have been notified."
        except Exception as _abe:
            logger.warning(f"venue charge artists block failed for txn {txn['id']}: {_abe}")

        # Audit fix (May 2026 part 5): HTML-escape venue_name/artist_name
        # before they're substituted into the email body — venue can set
        # their display name to anything including HTML chars.
        variables = {
            "artists_block": _artists_block,
            "artists_notified": _artists_notified,
            "review_buttons": _rv_buttons,
            # The one clause that cannot be the same for both. It is a
            # template VARIABLE rather than two templates, so the receipt,
            # the per-act breakdown and the review buttons stay in one
            # place -- and it must be supplied on every send, because a
            # `{{var}}` the sender omits reaches the inbox as literal text
            # (see Changelog 2026-11-18g).
            "payment_sentence": ("your bank payment has cleared" if via_ach
                                 else "your card has been charged"),
            # Act type + lineup, like every other gig email (2026-11-15).
            # priced per lineup it is also WHY this figure is this figure.
            **_gp.email_lineup_vars(conn, txn["gig_id"], artist_id=txn["artist_id"]),
            "venue_name": _esc(gig_info["venue_name"] or ""),
            "artist_name": _esc(artist_name),
            "date": gig_info["date"] or "",
            "pay": _vpc_pay_str,
            "venue_fee": f"{venue_fee:.2f}",
            "total_charged": f"{total_charged:.2f}",
            "slot_times": _compute_slot_times_sqlite(conn, txn["gig_id"]),
            "venue_id": str(gig_info["vid"] or venue_id),
            "gig_id": str(gig_info["gig_id"] or ""),
        }

        # The one path that always expanded sections; now it is the shared
        # `_render_vars` that every path in this module uses.
        subject, body = _render_vars(tmpl["subject"], tmpl["body"], variables)

        _delivered = False
        if _pref_enabled(conn, 'venue', venue_id, 'venue_payment_charged'):
            emails = _get_entity_emails(conn, 'venue', venue_id)
            for email in emails:
                _send_html_email(settings, email, subject, body,
                    template_key='venue_payment_charged')
                _delivered = True

        logger.info(f"Venue charged email sent for txn {txn['id']}")

        # Only now is the ask on its way, so only now does it count as made.
        if _delivered and _rv_pending:
            try:
                from backend.routes import review_links as _rl2
                _rl2.record_asked(conn, txn["gig_id"], venue_id,
                                  [k for k, _n, _u in _rv_pending])
                logger.info(f"Venue review ask carried by the charge email for gig "
                            f"{txn['gig_id']} ({len(_rv_pending)} act(s))")
            except Exception as _rve2:
                logger.warning(f"recording venue review ask failed: {_rve2}")

        # The text message that goes with it (2026-11-18) -- same gap as
        # the artist side in `_send_payout_email`: "Payment Charged" has
        # had a Text toggle in the profile UI since SMS shipped, and this
        # module never reaches EmailService, where SMS is dispatched from.
        # Plain values, not the `_esc`'d ones above: an SMS is not HTML.
        # Gated on `_delivered` (the email preference), which is how
        # EmailService already behaves.
        if _delivered:
            try:
                from backend.db import SessionLocal as _SLsms
                from backend.sms_service import (notify_entity as _sms_notify,
                                                 sms_short_date as _sms_date)
                _sdb = _SLsms()
                try:
                    _sms_notify(_sdb, 'venue', venue_id,
                                'venue_payment_charged', {
                                    'total_charged': f"{total_charged:.2f}",
                                    'artist_name': _act_names,
                                    'date': _sms_date(gig_info["date"]),
                                })
                finally:
                    _sdb.close()
            except Exception as _se:
                logger.warning(f"venue charge SMS dispatch failed for txn {txn['id']}: {_se}")

        # The in-app notification (2026-11-18). The artist side has had
        # one per payout since the May audit (`payout_paid`); the venue
        # had only the email, so a venue whose card was charged had
        # nothing in its Activity Center -- and nothing at all if it had
        # switched the charge email off.
        #
        # Deliberately NOT gated on `_delivered`: that is the EMAIL
        # preference, and the Activity Center is the record of what
        # happened to this venue's money, not a message it subscribed to.
        try:
            from backend.db import SessionLocal as _SLvn
            _ndb = _SLvn()
            try:
                _what = ("Your bank payment of" if via_ach
                         else "Your card was charged")
                _msg = (f"{_what} ${total_charged:,.2f} for the "
                        f"{format_email_date(gig_info['date'])} gig"
                        f"{' has cleared' if via_ach else ''}.")
                if _act_names:
                    _msg += f" Payout to {_act_names} is on the way."
                _nsvc.notify_venue_team(
                    _ndb, venue_id, "venue_payment_charged",
                    "Payment Cleared" if via_ach else "Payment Charged",
                    _msg, gig_id=txn["gig_id"])
                _ndb.commit()
            finally:
                _ndb.close()
        except Exception as _vne:
            logger.warning(f"venue charge notification failed for txn {txn['id']}: {_vne}")
    except Exception as e:
        logger.error(f"Venue charged email error: {e}")


# Audit fix (May 2026 part 3): variables that get interpolated into the
# hardcoded HTML email bodies below are now passed through `_esc()` so a
# venue with HTML chars in its name (or a Stripe reason string with raw
# markup) can't break the layout or inject script-shaped content. TODO:
# follow up with a full migration to backend.email_templates so admins
# can edit copy from the Admin > Email Templates UI.
def _esc(s):
    import html as _h
    return _h.escape("" if s is None else str(s), quote=False)


def _send_charge_failed_email(conn, txn, reason):
    """Notify EVERY artist on the gig that the venue's payment failed for good.

    2026-11-18: this reached nobody. It is called from
    `_handle_charge_failure` with the PARENT `venue_charge` row, and on
    every such row in this database `artist_id` and `to_user_id` are both
    NULL -- the parent is the venue's charge, the artists hang off it as
    `artist_payout` children. So the artist lookup resolved to NULL, and
    `_get_entity_emails(conn, 'artist', None)` returned nothing: the one
    email that tells an artist "the venue's card bounced, you are not
    getting paid, and we have suspended them" was never sent. On a
    multi-act night it would have had to go to all of them anyway.

    Resolves the payees from the charge's own payout children, which is the
    only authoritative list of who this charge was going to pay, and falls
    back to `txn.artist_id` for a child row passed in directly.
    """
    try:
        gig_info = conn.execute("""
            SELECT g.date, v.venue_name
            FROM gigs g JOIN venues v ON g.venue_id = v.id
            WHERE g.id = ?
        """, (txn["gig_id"],)).fetchone()
        if not gig_info:
            return

        payees = conn.execute("""
            SELECT t.artist_id, a.name AS artist_name
            FROM transactions t
            JOIN artists a ON a.id = t.artist_id
            WHERE t.parent_transaction_id = ?
              AND t.transaction_type = 'artist_payout'
            ORDER BY t.id
        """, (txn["id"],)).fetchall()
        if not payees:
            _aid = txn["artist_id"] if "artist_id" in txn.keys() else None
            if _aid:
                payees = conn.execute(
                    "SELECT id AS artist_id, name AS artist_name FROM artists WHERE id = ?",
                    (_aid,)
                ).fetchall()
        if not payees:
            logger.error(
                f"Charge failed email: no payee for txn {txn['id']} "
                f"(gig {txn['gig_id']}) — nobody was told the charge failed"
            )
            return

        settings = _get_smtp_settings(conn)
        _vname  = _esc(gig_info['venue_name'])
        _gdate  = _esc(gig_info['date'])
        _reason = _esc(reason)
        for _p in payees:
            _aname = _esc(_p["artist_name"] or 'there')
            # What THIS act was owed, not the venue's whole charge. The payout
            # child row is the artist's figure; the parent is the venue's.
            # 2026-11-18: the email never named a number, which is the first
            # thing an unpaid musician needs in order to chase it.
            # A plain money string, not markup: the template puts it in its
            # own highlighted row. Blank when there is no payout child row,
            # which hides that row instead of printing "$".
            _owed = ""
            try:
                _oc = conn.execute(
                    "SELECT artist_payout_cents, amount_cents FROM transactions "
                    "WHERE parent_transaction_id = ? AND transaction_type = 'artist_payout' "
                    "AND artist_id = ?", (txn["id"], _p["artist_id"])).fetchone()
                _c = _oc and ((_oc["artist_payout_cents"] or 0) or (_oc["amount_cents"] or 0))
                if _c:
                    _owed = f"${_c / 100:,.2f}"
            except Exception:
                pass
            variables = {
                # This act's own lineup, not the gig's advertised list --
                # `email_lineup_vars` with an artist_id answers what THAT
                # booking locked in.
                **_gp.email_lineup_vars(conn, txn["gig_id"],
                                        artist_id=_p["artist_id"]),
                'artist_name': _aname,
                'venue_name': _vname,
                'date': _esc(format_email_date(gig_info['date'])),
                'reason': _reason,
                # Sectioned in the template: a legacy transaction with no
                # payout child row leaves this blank, and the "You are owed"
                # row disappears rather than printing an empty figure.
                'owed_amount': _owed,
            }
            subject, body = _render_template(
                conn, 'artist_venue_charge_failed', variables,
                'Payment issue \u2014 {{venue_name}} gig on {{date}}',
                """<p>Hi {{artist_name}},</p>
                    <p>We were unable to collect payment from <strong>{{venue_name}}</strong>
                    for your gig on <strong>{{date}}</strong> after multiple attempts,
                    so your payout{{#owed_amount}} of <strong>{{owed_amount}}</strong>{{/owed_amount}} has not gone out.</p>
                    <p><strong>Reason:</strong> {{reason}}</p>
                    <p>We have suspended the venue&rsquo;s account: they are hidden from
                    artists and cannot post, book or blast until this is resolved.
                    The moment they add a working payment method, the charge is
                    retried automatically and you are paid.</p>
                    <p><strong>Please also reach out to the venue directly.</strong>
                    You played the gig and they owe you for it &mdash; a message
                    from you is often what gets the card updated. Your message
                    thread for this gig is on the gig in your GigsFill calendar.
                    If you get nowhere, reply to this email and we will step in.</p>
                    <p>&mdash; The GigsFill Team</p>""")
            for email in _get_entity_emails(conn, 'artist', _p["artist_id"]):
                _send_html_email(settings, email, subject, body,
                    template_key='artist_venue_charge_failed')
            logger.info(f"Charge failed email sent to artist {_p['artist_id']} for txn {txn['id']}")
    except Exception as e:
        logger.error(f"Charge failed email error: {e}")


def _send_venue_payment_warning(conn, txn, venue_id, attempt):
    """Warn the venue that their card was declined — a retry is still coming.

    Template: `venue_charge_failed_retry`.

    Only ever called on a NON-final attempt: `_handle_charge_failure`
    sends this from the `else` branch of `new_attempts >=
    MAX_CHARGE_ATTEMPTS`, and the final attempt sends
    `_send_venue_suspended_email` instead. The hardcoded body this
    replaced carried "This was the final attempt" and "Your venue has
    been suspended" behind a `remaining > 0` conditional that could never
    be false, so the template has no such branch — two wordings an admin
    could edit and never send are worse than one that is true.
    """
    try:
        venue_info = conn.execute("SELECT venue_name FROM venues WHERE id = ?", (venue_id,)).fetchone()
        gig_info = conn.execute("SELECT date FROM gigs WHERE id = ?", (txn["gig_id"],)).fetchone()
        if not venue_info:
            return
        settings = _get_smtp_settings(conn)
        emails = _get_entity_emails(conn, 'venue', venue_id)
        # What the venue is being charged, which the old body never named.
        _cents = ((txn["venue_charge_cents"] if "venue_charge_cents" in txn.keys() else None)
                  or (txn["amount_cents"] if "amount_cents" in txn.keys() else None) or 0)
        variables = {
            # Act type + lineup, like every other gig email (2026-11-15,
            # the venue: "just make sure all emails contain artist type and
            # lineup for gig"). The rows are gated on these two, so a
            # sender that leaves them out just drops the rows.
            **_gp.email_lineup_vars(conn, txn["gig_id"]),
            'venue_name': _esc(venue_info['venue_name']),
            'date': _esc(format_email_date(gig_info['date']) if gig_info else 'N/A'),
            'amount': f"{_cents / 100:,.2f}",
            'attempt': attempt,
            'max_attempts': MAX_CHARGE_ATTEMPTS,
        }
        subject, body = _render_template(
            conn, 'venue_charge_failed_retry', variables,
            '⚠️ Payment failed for your {{date}} gig — action required',
            """<p>Hi there,</p>
                <p>We attempted to charge your card for the gig on <strong>{{date}}</strong>
                at <strong>{{venue_name}}</strong>, but the charge was declined.</p>
                <p><strong>Attempt {{attempt}} of {{max_attempts}}.</strong> We will retry tomorrow.</p>
                <p>Please update your payment card immediately to avoid service
                interruption and venue suspension.</p>
                <p>— The GigsFill Team</p>""")
        for email in emails:
            _send_html_email(settings, email, subject, body,
                template_key='venue_charge_failed_retry')
    except Exception as e:
        logger.error(f"Venue warning email error: {e}")


def _send_venue_suspended_email(conn, venue_id, reason):
    """Notify the venue that they have been suspended.

    Template: `venue_suspended_payment`.

    The bullets and the "not cancelled" paragraph are the owner's
    freeze-never-cancel decision (2026-11-18) said out loud to the venue;
    what actually enforces them is `services/venue_suspension.py`. If that
    list of what is blocked changes, this template is one of the three
    places that has to change with it — the others are the artist-facing
    `artist_venue_charge_failed` and the `GATED` list in
    tests/test_a_suspension_that_actually_suspends.py.
    """
    try:
        venue_info = conn.execute("SELECT venue_name FROM venues WHERE id = ?", (venue_id,)).fetchone()
        if not venue_info:
            return
        settings = _get_smtp_settings(conn)
        emails = _get_entity_emails(conn, 'venue', venue_id)
        variables = {
            'venue_name': _esc(venue_info['venue_name']),
            'reason': _esc(reason),
            'max_attempts': MAX_CHARGE_ATTEMPTS,
        }
        subject, body = _render_template(
            conn, 'venue_suspended_payment', variables,
            '🚫 {{venue_name}} is suspended — payment issue',
            """<p>Hi there,</p>
                <p>Your venue <strong>{{venue_name}}</strong> has been
                <span style="color:#dc2626;font-weight:700;">suspended</span> due to payment issues.</p>
                <p><strong>Reason:</strong> {{reason}}</p>
                <div style="background:#fef2f2;border:1px solid #fca5a5;border-radius:8px;padding:16px;margin:16px 0;">
                <p style="margin:0;color:#991b1b;font-weight:600;">While suspended:</p>
                <ul style="color:#991b1b;margin:8px 0;">
                <li>Your venue profile is hidden from artists</li>
                <li>Your gigs are not visible in search results</li>
                <li>You cannot post new gigs, edit gigs, book artists,
                    approve bookings or send blasts</li>
                <li>Artists with booked gigs have been notified of the payment issue</li>
                </ul>
                </div>
                <p><strong>Your existing bookings are not cancelled.</strong> Those
                artists keep their dates and are still expected to play &mdash; and
                you still owe them for any night they have already played.
                Cancelling and messaging stay available to you throughout.</p>
                <p>To reactivate, log in and add a valid payment method in your
                Payments tab. Everything is restored immediately, and any charge
                we could not collect is retried automatically, which pays the
                artists who are waiting.</p>
                <p>— The GigsFill Team</p>""")
        for email in emails:
            _send_html_email(settings, email, subject, body,
                template_key='venue_suspended_payment')
    except Exception as e:
        logger.error(f"Venue suspended email error: {e}")


def _send_transfer_failed_emails(conn, txn, venue_id):
    """Notify artist and venue when transfer fails (admin-editable templates)"""
    try:
        # Resolve artist by txn.artist_id (the correct payee); fall back to
        # user_id only for legacy rows. See _send_payout_email for the
        # full incident write-up.
        _txn_artist_id = txn["artist_id"] if "artist_id" in txn.keys() else None
        if _txn_artist_id:
            gig_info = conn.execute("""
                SELECT g.date, g.start_time, g.end_time, g.pay, v.venue_name,
                       a.name as artist_name, a.id as artist_id
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.id = ?
                WHERE g.id = ?
            """, (_txn_artist_id, txn["gig_id"])).fetchone()
        else:
            gig_info = conn.execute("""
                SELECT g.date, g.start_time, g.end_time, g.pay, v.venue_name,
                       a.name as artist_name, a.id as artist_id
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.user_id = ?
                WHERE g.id = ?
            """, (txn["to_user_id"], txn["gig_id"])).fetchone()
        if not gig_info:
            return

        settings = _get_smtp_settings(conn)
        gig_summary = _get_gig_summary(conn, txn)
        payout = f"{txn['artist_payout_cents']/100:.2f}"
        venue_charge = f"{txn['venue_charge_cents']/100:.2f}"

        # Bug fix (Jul 2026 unification): use THIS artist's slot times.
        # Previously used gig-level start_time/end_time — for a multi-slot
        # gig where the artist's slot was e.g. 8-10pm within a 7-11pm gig,
        # the failed-transfer email showed 7-11pm (the umbrella window)
        # instead of the actual slot the artist worked. gig-level is
        # only used as fallback when no booked slot for this artist.
        _slot_row = conn.execute(
            "SELECT start_time, end_time FROM gig_slots "
            "WHERE gig_id = ? AND artist_id = ? AND status = 'booked' "
            "ORDER BY slot_number ASC LIMIT 1",
            (txn["gig_id"], gig_info["artist_id"])
        ).fetchone() if gig_info["artist_id"] else None
        _st = (_slot_row["start_time"] if _slot_row else None) or gig_info['start_time']
        _et = (_slot_row["end_time"]   if _slot_row else None) or gig_info['end_time']

        # --- Artist email ---
        tmpl = conn.execute(
            "SELECT subject, body FROM email_templates WHERE template_key = 'transfer_failed_artist'"
        ).fetchone()

        # Audit fix (May 2026 part 5): escape user-controlled fields and
        # the gig_summary (built from DB) so a venue/artist name containing
        # HTML doesn't break the email layout.
        variables = {
            # Act type + lineup, like every other gig email (2026-11-15).
            # priced per lineup it is also WHY this figure is this figure.
            **_gp.email_lineup_vars(conn, txn["gig_id"], artist_id=txn["artist_id"]),
            'artist_name': _esc(gig_info['artist_name'] or 'Artist'),
            'venue_name': _esc(gig_info['venue_name']),
            'date': format_email_date(gig_info['date']),
            'start_time': _format_time_12h(_st),
            'end_time': _format_time_12h(_et),
            'gig_summary': _esc(gig_summary),
            'payout_amount': payout,
            'venue_charge': venue_charge,
        }

        if tmpl:
            subject, body = _render_vars(tmpl["subject"], tmpl["body"], variables)
        else:
            _vn = _esc(gig_info['venue_name'])
            _an = _esc(gig_info['artist_name'] or 'there')
            _gd = _esc(gig_info['date'])
            _gs = _esc(gig_summary)
            subject = f"Payment Update — {gig_info['venue_name']} gig on {gig_info['date']}"
            body = f"""<p>Hi {_an},</p>
                <p><strong>{_gs}</strong></p>
                <p>The venue was successfully charged but the transfer to you failed.</p>
                <p>Artist payout: <strong>${payout}</strong></p>
                <p>The GigsFill team is working on this issue and you will receive your payment as soon as possible.</p>
                <p>— The GigsFill Team</p>"""

        if _pref_enabled(conn, 'artist', gig_info["artist_id"], 'artist_venue_payment_issue'):
            artist_emails = _get_entity_emails(conn, 'artist', gig_info["artist_id"])
            for email in artist_emails:
                _send_html_email(settings, email, subject, body,
                    template_key='transfer_failed_artist')
        logger.info(f"Transfer failed email sent to artist for txn {txn['id']}")

        # --- Venue email ---
        tmpl = conn.execute(
            "SELECT subject, body FROM email_templates WHERE template_key = 'transfer_failed_venue'"
        ).fetchone()

        if tmpl:
            subject, body = _render_vars(tmpl["subject"], tmpl["body"], variables)
        else:
            _an2 = _esc(gig_info['artist_name'] or 'Artist')
            _gd2 = _esc(gig_info['date'])
            _gs2 = _esc(gig_summary)
            subject = f"Payment Update — {gig_info['artist_name'] or 'Artist'} gig on {gig_info['date']}"
            body = f"""<p>Hi there,</p>
                <p><strong>{_gs2}</strong></p>
                <p>You were charged <strong>${venue_charge}</strong> but the transfer to the artist failed.</p>
                <p>Artist payout: <strong>${payout}</strong></p>
                <p>The GigsFill team is working on this issue and the artist will receive their payment as soon as possible.</p>
                <p>— The GigsFill Team</p>"""

        if _pref_enabled(conn, 'venue', venue_id, 'transfer_failed_venue'):
            venue_emails = _get_entity_emails(conn, 'venue', venue_id)
            for email in venue_emails:
                _send_html_email(settings, email, subject, body,
                    template_key='transfer_failed_venue')
        logger.info(f"Transfer failed email sent to venue for txn {txn['id']}")

    except Exception as e:
        logger.error(f"Transfer failed email error: {e}")

# ══════════════════════════════════════════════════════════════════════
# Forgotten drafts (2026-11-20)
#
# The owner asked for this unprompted, while the draft feature was being
# built: *"also think about alerting venue user if they forget they put
# gigs draft and never published"*.
#
# The failure is silent and expensive. A venue builds a year of dates,
# forgets to press Publish, and believes its calendar is live while every
# artist sees nothing. Nothing errors, nothing bounces, and the venue
# finds out when the room is empty.
#
# Two alerts, deliberately split by who is looking:
#
#   * the banner on the venue calendar, which is free, appears every time
#     they open the page, and is the primary one;
#   * this email, which is the backstop for a venue that is NOT looking --
#     and it only fires when publishing late actually COSTS something.
#
# That threshold is not arbitrary. The open-gig blast goes out at 4w / 2w
# / 1w / 36h before the date, so a draft published inside four weeks has
# already missed at least one window and reaches fewer artists. Outside
# four weeks there is nothing lost yet and nothing worth emailing about:
# an unpublished date eleven months out is a venue planning ahead, not a
# venue with a problem.
# ══════════════════════════════════════════════════════════════════════

DRAFT_REMINDER_WINDOW_DAYS = 28

def remind_unpublished_drafts(conn, tz=None, today=None, now=None):
    """Email each venue whose unpublished gigs are getting close.

    Hourly-safe. `_claim_once` keys on (soonest draft gig, week), so a
    venue gets at most one of these per week no matter how often the tick
    runs -- and a fresh one next week if the drafts are still sitting
    there. The claim is an atomic INSERT on `gig_email_log`'s UNIQUE
    (gig_id, notification_key), not a SELECT, so two scheduler processes
    cannot both send.

    **The clock.** `gigs.date` is venue-local naive text, and this server
    runs UTC -- so `date('now')` is 5-8 hours AHEAD of every US venue and
    for part of every day would drop the drafts dated *tomorrow local*.
    Per CLAUDE.md the rows here belong to one venue at a time, so the
    comparison uses `venue_today(conn, venue_id, tz)` and binds the
    result rather than asking SQL for the time. Note which direction that
    bug would run: an under-inclusive window silently emails nobody, and
    an email nobody gets is indistinguishable from a venue with no drafts.

    `today` is injectable because a test for a date window that cannot
    control the clock either passes vacuously or fails for eight hours a
    night -- which three tests in this repo did before anyone noticed.

    **Claim first, then send.** `_claim_once` writes through the raw
    connection; `_get_entity_emails` reads through it too, so no
    `SessionLocal` is opened anywhere in this loop. That is deliberate --
    interleaving a claim with an open ORM session is what made
    `_warn_artists_on_upcoming_gigs` silently skip artists with only a
    WARNING in the log (CLAUDE.md).
    """
    try:
        venues = conn.execute(
            """SELECT DISTINCT venue_id FROM gigs
                WHERE COALESCE(is_draft, 0) = 1"""
        ).fetchall()
    except Exception as e:
        logger.warning(f"[DRAFT_REMINDER] could not list venues: {e}")
        return 0

    # The canonical resolver, called ONCE rather than per venue: it opens
    # its own connection when handed no session, and re-reading
    # `platform_settings` for every venue would be a connection per venue
    # for a value that cannot change mid-sweep. Not re-typed inline --
    # `site_url` has a default and a strip-trailing-slash rule, and a
    # second copy of those is how the two drift.
    from backend.email_service import site_base_url as _gf_site
    try:
        site = _gf_site()
    except Exception as e:
        logger.warning(f"[DRAFT_REMINDER] site_url lookup failed: {e}")
        site = "https://gigsfill.com"

    sent = 0
    for vrow in venues:
        venue_id = vrow[0]
        try:
            # `now` rather than `today`: pinning the clock exercises
            # `venue_today`, pinning the answer skips it. Both are
            # accepted -- `today` stays for the tests that only need a
            # fixed date -- but the clock is what the three-clocks rule
            # is about, so it is the one a new test should use.
            v_today = today or venue_today(conn, venue_id, tz=tz, now=now)
            cutoff = (datetime.strptime(v_today, "%Y-%m-%d")
                      + timedelta(days=DRAFT_REMINDER_WINDOW_DAYS)
                      ).strftime("%Y-%m-%d")

            # Everything still unpublished, and the subset that is close
            # enough to be losing blast windows. Past-dated drafts are
            # counted in the total but never trigger the email -- they are
            # already lost, and nagging about them weekly forever is how a
            # reminder gets filtered to a folder nobody opens.
            rows = conn.execute(
                """SELECT id, date FROM gigs
                    WHERE venue_id = ? AND COALESCE(is_draft, 0) = 1
                    ORDER BY date ASC""", (venue_id,)
            ).fetchall()
            if not rows:
                continue
            soon = [r for r in rows
                    if v_today <= str(r[1] or "") <= cutoff]
            if not soon:
                continue

            anchor_gig_id, soonest_date = soon[0][0], soon[0][1]
            # One per venue per ISO week. The anchor is the soonest draft,
            # so publishing it and leaving the rest legitimately earns
            # another reminder for whatever is now soonest.
            week = datetime.strptime(v_today, "%Y-%m-%d").strftime("%G-W%V")
            if not _claim_once(conn, anchor_gig_id, venue_id,
                               f"draft_unpublished_{week}"):
                continue

            settings = _get_smtp_settings(conn)
            emails = _get_entity_emails(conn, "venue", venue_id)
            if not emails:
                logger.info(f"[DRAFT_REMINDER] venue {venue_id} has no "
                            f"reachable email; claim already taken")
                continue
            vname = (conn.execute("SELECT venue_name FROM venues WHERE id = ?",
                                  (venue_id,)).fetchone() or ["your venue"])[0]

            # WHICH VENUE THIS IS, because the email's reason to hurry
            # is only true at one kind (2026-12-04). The owner, reading
            # Aztec's copy of it: *"it says 'we send your open gigs to
            # nearby artists four weeks, ....' Is this true? I thought
            # this type of venue that hand-books we got rid of
            # notifications."*
            #
            # He is right and the email was wrong. All three automatic
            # blasts -- `process_open_gig_notifications`,
            # `process_radius_blast`, `fire_cancelled_gig_blast` -- are
            # gated off at a `venue_books` venue by
            # `booking_mode.not_venue_books_sql` (2026-11-21), so
            # publishing late costs that venue none of what the sentence
            # claimed. Manufactured urgency in a reminder is worse than
            # no reminder: the next true one gets filtered with it.
            #
            # TWO POSITIVE FLAGS from one condition, which is this
            # repo's rule -- there is no `{{^var}}` pass and sections do
            # not nest, so an inverted section mails as literal text
            # (CLAUDE.md). Falls to the ARTIST-BOOKS wording on a lookup
            # failure, because that is the commoner venue and the
            # sentence it gets is the one that was always there.
            try:
                from backend.services.booking_mode import venue_books_sql
                _vb_row = conn.execute(
                    f"SELECT {venue_books_sql('v')} FROM venues v "
                    f"WHERE v.id = ?", (venue_id,)).fetchone()
                _hand_books = bool(_vb_row and _vb_row[0])
            except Exception as _me:
                logger.warning(f"[DRAFT_REMINDER] venue {venue_id} mode "
                               f"lookup failed, using the open-gig "
                               f"wording: {_me}")
                _hand_books = False

            subject, body = _render_template(
                conn, "venue_unpublished_drafts",
                {
                    "venue_name": vname or "your venue",
                    "draft_count": str(len(rows)),
                    "soon_count": str(len(soon)),
                    "soonest_date": str(soonest_date or ""),
                    "venue_books": "1" if _hand_books else "",
                    "artist_books": "" if _hand_books else "1",
                    "calendar_url": f"{site}/app/venue-create-gigs.html?venue_id={venue_id}",
                },
                f"{len(rows)} unpublished gig(s) — artists cannot see them",
                f"<p>Hi {vname}, you have {len(rows)} gig(s) saved as drafts "
                f"and never published. {len(soon)} of them fall within the "
                f"next four weeks, the soonest on {soonest_date}. "
                + ("Artists cannot see a draft, so nobody can mark "
                   "themselves available for it and you have nobody to "
                   "pick from."
                   if _hand_books else
                   "Artists cannot see or book a draft.")
                + f" Open your calendar and press Publish All Gigs.</p>"
                f'<p><a href="{site}/app/venue-create-gigs.html?venue_id={venue_id}">'
                f"Review my calendar</a></p>",
            )
            for addr in emails:
                _send_html_email(settings, addr, subject, body,
                    template_key='venue_unpublished_drafts')
            sent += 1
            logger.info(f"[DRAFT_REMINDER] venue {venue_id}: {len(rows)} draft(s), "
                        f"{len(soon)} within {DRAFT_REMINDER_WINDOW_DAYS}d, "
                        f"soonest {soonest_date} -> {len(emails)} recipient(s)")
        except Exception as e:
            # Per-venue isolation, like `process_payouts_now`'s loop: one
            # venue's bad row must not stop every venue after it.
            logger.warning(f"[DRAFT_REMINDER] venue {venue_id} failed: {e}",
                           exc_info=True)
    return sent



# ── PRO license expiry reminders ─────────────────────────────────────────

def remind_expiring_pro_licenses(conn, tz=None, today=None, now=None):
    """Tell each venue, once, before a public performance license runs out.

    2026-12-23, the owner: *"we could add a simple alert system, that the
    user can check for each row, send me an email and notification in the
    Activity Center, that this license is expiring, renew now. Default this
    setting as on, so the user is reminded that this license is expiring"*.

    **The switch is the row's.** `pro_licenses.expiry_alerts` is per
    license, defaulting ON, and NULL reads as on -- so this is not an
    `email_preferences` type and does not consult one. The venue's answer
    is the tick box beside the date it set.

    **Hourly-safe, and the claim is the whole rate limit.** Every notice is
    an `INSERT OR IGNORE` into `pro_license_alerts` on
    `(pro_license_id, expiration_date, tier)` BEFORE anything is sent. That
    key cannot drift: pushing a renewal out by a year legitimately re-arms
    all three notices, while a sweep that runs every hour sends each of
    them exactly once. A per-entity claim keyed on something that MOVES is
    not a rate limit -- see the `remind_unfinalized_picks` tombstone below,
    where the anchor advanced and produced roughly one email a day.

    **One email per venue per tick, not one per license.** A room carrying
    ASCAP, BMI and SESAC on the same renewal date would otherwise get three
    in the same minute, which is how a true reminder gets filtered along
    with the next one.

    **The clock.** These rows span venues, so there is no single date to
    bind (CLAUDE.md, "three clocks"): the SQL bound is widened by a day at
    each end with `venue_clock.utc_floor` / `utc_ceiling`, deliberately
    over-inclusive, and each row is then measured against ITS OWN venue's
    today, resolved once per venue. A widened bound on its own is half a
    fix -- it adds a stale day rather than losing one.

    **Nothing is enforced on an expiry date.** No booking, charge or payout
    reads it; the reminder is a courtesy, which is why every failure path
    here is a warning and a skipped venue rather than a raise.
    """
    from backend.services import pro_license as _pl
    from backend.services import venue_clock as _vc

    # Over-inclusive on purpose, and narrowed per row below. The floor
    # reaches back over the expired grace window, the ceiling forward over
    # the widest reminder tier.
    _floor = _vc.utc_floor(_pl.EXPIRED_GRACE_DAYS + 1)
    _ceil = _vc.utc_ceiling(max(_pl.EXPIRY_TIERS))
    try:
        rows = conn.execute(
            """SELECT pl.id, pl.venue_id, pl.pro_name, pl.expiration_date,
                      pl.expiry_alerts, pl.license_number
                 FROM pro_licenses pl
                 JOIN venues v ON v.id = pl.venue_id
                WHERE pl.expiration_date IS NOT NULL
                  AND TRIM(pl.expiration_date) != ''
                  AND pl.expiration_date >= ?
                  AND pl.expiration_date <= ?
                  AND COALESCE(pl.expiry_alerts, 1) != 0
                  AND v.deleted_at IS NULL
                ORDER BY pl.venue_id, pl.expiration_date""",
            (_floor, _ceil)
        ).fetchall()
    except Exception as e:
        logger.warning(f"[PRO_EXPIRY] could not list licenses: {e}")
        return 0

    if not rows:
        return 0

    by_venue = {}
    for r in rows:
        by_venue.setdefault(r[1], []).append(r)

    from backend.email_service import site_base_url as _gf_site
    try:
        site = _gf_site()
    except Exception as e:
        logger.warning(f"[PRO_EXPIRY] site_url lookup failed: {e}")
        site = "https://gigsfill.com"

    sent = 0
    for venue_id, lics in by_venue.items():
        try:
            # `now` rather than `today` is what a new test should inject:
            # pinning the clock exercises `venue_today`, pinning the answer
            # skips the only thing the three-clocks rule is about.
            v_today = today or venue_today(conn, venue_id, tz=tz, now=now)
            _t0 = datetime.strptime(v_today, "%Y-%m-%d")

            due = []
            for r in lics:
                exp = str(r[3] or "").strip()
                try:
                    days_out = (datetime.strptime(exp, "%Y-%m-%d") - _t0).days
                except ValueError:
                    # A date this venue typed that is not a date. Skipped
                    # silently rather than raised: the panel's own input is
                    # a date picker, so this is a legacy or imported value.
                    continue
                tier = _pl.expiry_tier(days_out)
                if not tier:
                    continue
                due.append((r, exp, days_out, tier))

            if not due:
                continue

            # CLAIM EVERYTHING FIRST, then send. Two reasons, and both have
            # cost this repo an incident: two scheduler processes must not
            # both send (the INSERT is atomic, a SELECT would not be), and
            # an uncommitted write held across a send deadlocks against
            # `_log_email`, which opens its own session per message
            # (CLAUDE.md, 2026-12-07).
            claimed = []
            for (r, exp, days_out, tier) in due:
                try:
                    cur = conn.execute(
                        """INSERT OR IGNORE INTO pro_license_alerts
                               (pro_license_id, venue_id, expiration_date, tier)
                           VALUES (?, ?, ?, ?)""",
                        (r[0], venue_id, exp, tier)
                    )
                    if cur.rowcount:
                        claimed.append((r, exp, days_out, tier))
                except Exception as _ce:
                    logger.warning(f"[PRO_EXPIRY] claim failed for license "
                                   f"{r[0]} ({tier}): {_ce}")
            conn.commit()
            if not claimed:
                continue

            settings = _get_smtp_settings(conn)
            emails = _get_entity_emails(conn, "venue", venue_id)
            vname = (conn.execute("SELECT venue_name FROM venues WHERE id = ?",
                                  (venue_id,)).fetchone() or ["your venue"])[0]

            # Soonest first, so the subject names the one that matters most.
            claimed.sort(key=lambda c: c[2])
            _lead = claimed[0]
            _any_expired = any(c[3] == "expired" for c in claimed)

            # `_render_vars` does NOT escape (unlike the three other
            # renderers), so anything composed here is escaped on the way
            # in -- a venue's own license name reaches a real inbox.
            import html as _html
            _items = []
            for (r, exp, days_out, tier) in claimed:
                _nm = _html.escape(str(r[2] or "License"))
                _phrase = _pl.tier_phrase(tier, days_out)
                _when = ("expired on" if tier == "expired" and days_out < 0
                         else "expires")
                _items.append(
                    f"<strong style=\"color:#111827;\">{_nm}</strong> &mdash; "
                    f"{_phrase} ({_when} {_html.escape(exp)})")
            licenses_html = "<br>".join(_items)

            subject, body = _render_template(
                conn, "venue_pro_license_expiring",
                {
                    "venue_name": _html.escape(str(vname or "your venue")),
                    "license_count": str(len(claimed)),
                    "soonest_name": _html.escape(str(_lead[0][2] or "License")),
                    "soonest_date": _html.escape(str(_lead[1])),
                    "soonest_phrase": _pl.tier_phrase(_lead[3], _lead[2]),
                    "licenses_html": licenses_html,
                    "any_expired": "1" if _any_expired else "",
                    "all_future": "" if _any_expired else "1",
                    # `emailcenter`, not `emails`. The TAB's address and
                    # its label have never matched -- the panel reads
                    # "Email Center" and the id is `emailcenter-tab` --
                    # and `switchTab` returns SILENTLY on a name it does
                    # not know, so the wrong one lands on the calendar
                    # with nothing to say it failed. Same trap as
                    # `?tab=tax` for `#taxes-tab`.
                    "settings_url": (f"{site}/app/venue-create-gigs.html"
                                     f"?venue_id={venue_id}&tab=emailcenter"
                                     f"&sub=licensing"),
                },
                f"Your {_lead[0][2] or 'performance'} license "
                f"{_pl.tier_phrase(_lead[3], _lead[2])}",
                f"<p>Hi {_html.escape(str(vname or 'there'))}, you asked to be "
                f"reminded before your public performance licenses run out.</p>"
                f"<p>{licenses_html}</p>"
                f"<p>Renewing is between you and the PRO. Once it is done, open "
                f"Settings &rarr; PRO Licensing and change the expiry date \u2014 "
                f"that is what arms the next reminder.</p>"
                f'<p><a href="{site}/app/venue-create-gigs.html?venue_id='
                f'{venue_id}&tab=emailcenter&sub=licensing">Open PRO '
                f'Licensing</a></p>',
            )
            for addr in emails:
                _send_html_email(settings, addr, subject, body,
                    template_key='venue_pro_license_expiring')
            if not emails:
                logger.info(f"[PRO_EXPIRY] venue {venue_id} has no reachable "
                            f"email; the claim is already taken")

            # The Activity Center row the owner asked for, beside the email.
            # One per venue per tick for the same reason the email is, and
            # stamped for the VENUE side -- an unstamped row shows on the
            # artist page too, which is the 2026-11-28 bug (CLAUDE.md).
            try:
                from backend.db import SessionLocal as _SLp
                _ndb = _SLp()
                try:
                    _plural = "s" if len(claimed) > 1 else ""
                    _nsvc.notify_venue_team(
                        _ndb, venue_id, "pro_license_expiring",
                        ("Performance license expired" if _any_expired
                         else "Performance license expiring"),
                        (f"Your {_lead[0][2] or 'performance'} license "
                         f"{_pl.tier_phrase(_lead[3], _lead[2])} "
                         f"({_lead[1]})."
                         + (f" {len(claimed) - 1} other license{_plural} "
                            f"also need attention." if len(claimed) > 1 else "")
                         + " Renew it with the PRO, then update the expiry date "
                           "in Settings \u2192 PRO Licensing."))
                    _ndb.commit()
                finally:
                    _ndb.close()
            except Exception as _ne:
                logger.warning(f"[PRO_EXPIRY] venue {venue_id} notification "
                               f"failed: {_ne}")

            sent += 1
            logger.info(f"[PRO_EXPIRY] venue {venue_id}: "
                        f"{len(claimed)} license(s) due "
                        f"({', '.join(c[3] for c in claimed)}) -> "
                        f"{len(emails)} recipient(s)")
        except Exception as e:
            # Per-venue isolation, like `process_payouts_now`'s loop: one
            # venue's bad row must not stop every venue after it.
            logger.warning(f"[PRO_EXPIRY] venue {venue_id} failed: {e}",
                           exc_info=True)
    return sent


# `remind_unfinalized_picks` and its two windows lived here until
# 2026-12-06. It emailed a venue whose picked acts had never been sent
# their offer, and `venue_digest`'s gap list -- which already renders
# "Picked, offer never sent" off the IDENTICAL predicate, over the same
# 30-day window, for every venue rather than hand-booking ones only --
# had superseded it one day after it shipped. Two senders for one fact.
#
# The owner, on receiving one: *"how are we sending these reminder
# emails ... the venue user is gonna get spammed if they have tons of
# dates they've picked but haven't finalized ... I think these should be
# only sent as update emails, like once a week, which I think we
# currently have"*. He was right that we had it.
#
# The spam was real and worth recording, because the shape is reusable:
# the claim key was the SOONEST unsent pick's gig id, so the anchor
# ADVANCED every time the front night was finalized, cancelled or simply
# passed -- a run of consecutive picked dates therefore produced roughly
# one email a day, each one legitimately claiming a key nothing had
# claimed before. A per-entity claim keyed on something that moves is
# not a rate limit. The weekly digest claims `UNIQUE(venue_id, week)`
# instead, which cannot drift.
