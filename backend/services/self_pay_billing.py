"""Monthly billing for self-pay venues.

A self-pay venue uses GigsFill to organise its gigs — calendar, roster,
contracts, blasts — but pays its artists directly. No gig money moves
through the platform, so the per-gig Stripe cost does not apply and there
is nothing to take a cut of. What the venue owes is a fee for the tools,
accrued per booking in `routes/gigs.py` as a `transactions` row with
`transaction_type='self_pay_fee'`, `status='fee_accrued'` and
`venue_charge_cents` holding the fee alone.

Until this module existed those rows accrued and nothing ever billed them.

WHY MONTHLY, NOT PER BOOKING
    Stripe takes 2.9% + 30c of every charge. On a $5 flat fee that is 44.5c
    -- 8.9%. Eight of them cost $3.56. The same eight fees billed as one $40
    invoice cost $1.46. The fixed 30c is what makes small charges expensive,
    so the fees wait and go out together. Below `self_pay_min_invoice` the
    period does not bill at all and the fees roll into the next invoice,
    which is the same trade taken one step further.

THE STATE MACHINE
    transactions.status
        fee_accrued  -> owed, not yet on an invoice
        invoiced     -> on an open invoice, awaiting the charge
        paid         -> the invoice cleared
    self_pay_invoices.status
        open   -> built; charge due now or on a retry
        paid   -> card cleared
        failed -> MAX_ATTEMPTS exhausted; the venue is suspended
        void   -> admin cancelled it; its fees go back to fee_accrued

    A fee only ever leaves `fee_accrued` by being attached to an invoice,
    and only ever reaches `paid` through one. That is what makes the sweep
    safe to re-run: uninvoiced fees are the whole backlog, every time.

CONSEQUENCE OF NON-PAYMENT
    After MAX_ATTEMPTS the venue gets `venues.payment_status='suspended'`,
    which is the same flag a failed gig charge sets, and which already
    removes the venue and its gigs from the public feed
    (`routes/gigs.py` and `routes/venues.py` both filter on it). For a
    self-pay venue that is the only leverage there is: suspending our
    payments means nothing to a venue that does not use them.
"""
import logging
from datetime import date, datetime, timedelta

from sqlalchemy import bindparam, text

logger = logging.getLogger("gigsfill.self_pay_billing")

# Three tries, a day apart, then suspension. Matches the gig-charge path's
# MAX_CHARGE_ATTEMPTS so a venue's card failing means the same thing
# whichever kind of charge hit it.
MAX_ATTEMPTS = 3
RETRY_AFTER_HOURS = 24


# Every datetime this module writes or compares is a naive-UTC string in
# SQLite's own CURRENT_TIMESTAMP shape, "YYYY-MM-DD HH:MM:SS". That is not
# cosmetic: these columns are compared as TEXT, and `.isoformat()` puts a
# 'T' where CURRENT_TIMESTAMP puts a space. 'T' sorts after ' ', so mixing
# the two formats in one column makes `last_attempt_at <= cutoff` quietly
# wrong. The gig-charge path learned this the hard way (see the retry_at
# comment in payout_scheduler._handle_charge_failure).
_TS = "%Y-%m-%d %H:%M:%S"


def _now_dt():
    from backend.utils import utcnow_naive
    return utcnow_naive().replace(microsecond=0)


def _utcnow():
    return _now_dt().strftime(_TS)


# ──────────────────────────────────────────────────────────────────────
# Settings
# ──────────────────────────────────────────────────────────────────────

SETTING_KEYS = (
    "self_pay_billing_enabled",
    "self_pay_billing_day",
    "self_pay_min_invoice",
)


def read_settings(db):
    """The three billing knobs, with the same defaults db.py seeds."""
    rows = db.execute(
        text("SELECT setting_key, setting_value FROM platform_settings "
             "WHERE setting_key IN :keys").bindparams(
                 bindparam("keys", expanding=True)),
        {"keys": list(SETTING_KEYS)},
    ).fetchall()
    out = {r[0]: r[1] for r in rows}
    return {
        "enabled": str(out.get("self_pay_billing_enabled", "true")).strip().lower()
                   not in ("false", "0", "no", ""),
        "billing_day": _int(out.get("self_pay_billing_day"), 1, lo=1, hi=28),
        "min_invoice_cents": int(round(_float(out.get("self_pay_min_invoice"), 10.0) * 100)),
    }


def _int(v, default, lo=None, hi=None):
    try:
        n = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default
    if lo is not None and n < lo:
        return lo
    if hi is not None and n > hi:
        return hi
    return n


def _float(v, default):
    try:
        return float(str(v).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return default


# ──────────────────────────────────────────────────────────────────────
# Period maths
# ──────────────────────────────────────────────────────────────────────

def billing_period(today=None):
    """The month being billed: the one BEFORE `today`.

    Returns (period_start, period_end, end_exclusive) as 'YYYY-MM-DD'.
    Billing the previous month in arrears means a period is closed before
    it is charged — no proration, no mid-month adjustment, and a booking
    made on the last day of the month is on the invoice like any other.
    """
    today = today or date.today()
    first_of_this = date(today.year, today.month, 1)
    period_end_d = first_of_this - timedelta(days=1)
    period_start_d = date(period_end_d.year, period_end_d.month, 1)
    return (period_start_d.isoformat(), period_end_d.isoformat(),
            first_of_this.isoformat())


def is_billing_day(today, billing_day):
    """True on the configured day of the month.

    Clamped to 28 when read, so this never silently skips February.
    """
    return (today or date.today()).day == billing_day


# ──────────────────────────────────────────────────────────────────────
# Telling the venue
# ──────────────────────────────────────────────────────────────────────
#
# Every one of these is best-effort and wrapped: an email that fails to
# render must never roll back a charge that succeeded, nor stop the sweep
# reaching the next venue.

def _money(cents):
    return f"${(cents or 0) / 100:,.2f}"


def _period_label(period_start):
    try:
        return datetime.strptime(period_start, "%Y-%m-%d").strftime("%B %Y")
    except (TypeError, ValueError):
        return str(period_start or "")


def _esc(value):
    return (str(value if value is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _short_date(value):
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(str(value)[:10], fmt).strftime("%a, %b %d")
        except (TypeError, ValueError):
            continue
    return str(value or "")


def invoice_lines(db, invoice_id):
    """One row per booking: the gig date, who played it, and the fee.

    A venue that gets charged one number for several bookings has to be
    able to check it against their own diary without logging in. This is
    also what makes a dispute a two-minute conversation instead of an
    argument about a total.
    """
    return [dict(r) for r in db.execute(
        text("""SELECT t.venue_charge_cents AS fee_cents,
                       g.date               AS gig_date,
                       COALESCE(a.name, '') AS artist_name
                  FROM transactions t
                  JOIN gigs g    ON g.id = t.gig_id
                  LEFT JOIN artists a ON a.id = t.artist_id
                 WHERE t.self_pay_invoice_id = :id
                 ORDER BY g.date, t.id"""),
        {"id": invoice_id}).mappings().all()]


def _line_items_html(lines):
    """The rows for the table in the email. Every value is escaped here,
    because `line_items` is on the scheduler's HTML-safe key list and is
    therefore NOT escaped at render time."""
    out = []
    for ln in lines:
        out.append(
            '<tr>'
            '<td style="padding:7px 8px 7px 0;font-size:14px;color:#374151;'
            'border-bottom:1px solid #f3f4f6;">' + _esc(_short_date(ln["gig_date"])) + '</td>'
            '<td style="padding:7px 8px;font-size:14px;color:#374151;'
            'border-bottom:1px solid #f3f4f6;">' + (_esc(ln["artist_name"]) or "&mdash;") + '</td>'
            '<td align="right" style="padding:7px 0 7px 8px;font-size:14px;color:#111827;'
            'border-bottom:1px solid #f3f4f6;">' + _money(ln["fee_cents"]) + '</td>'
            '</tr>')
    return "".join(out)


def _venue_emails(db, venue_id):
    """Everyone on the venue account, not just the owner — a multi-user
    venue's billing contact is often not whoever signed up."""
    try:
        from backend.utils import get_all_entity_users
        return [u["email"] for u in get_all_entity_users(db, "venue", venue_id)
                if u.get("email")]
    except Exception as e:
        logger.warning("[SelfPayBilling] could not resolve venue %s emails: %s",
                       venue_id, e)
        return []


def _notify_venue(db, venue_id, template_key, variables):
    """Render a DB template and send it to the venue's users."""
    try:
        from backend.scheduler import (render_template, send_email,
                                       smtp_config_from_settings)
        settings = {r[0]: r[1] for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings")
        ).fetchall()}
        tpl = db.execute(
            text("SELECT subject, body FROM email_templates "
                 "WHERE template_key = :k LIMIT 1"), {"k": template_key}
        ).mappings().first()
        if not tpl:
            logger.warning("[SelfPayBilling] no email template %r", template_key)
            return 0
        cfg = smtp_config_from_settings(settings)
        subject = render_template(tpl["subject"], variables)
        body = render_template(tpl["body"], variables)
        sent = 0
        for addr in _venue_emails(db, venue_id):
            # `template_key` is this function's own parameter -- the key was
            # already in hand and simply never reached the log row.
            if send_email(cfg, addr, subject, body,
                          template_key=template_key):
                sent += 1
        logger.info("[SelfPayBilling] %s -> venue %s (%d recipient(s))",
                    template_key, venue_id, sent)
        return sent
    except Exception as e:
        logger.warning("[SelfPayBilling] %s to venue %s failed: %s",
                       template_key, venue_id, e)
        return 0



def _payments_url(venue_id):
    """The venue's Payments tab -- the one place a self-pay invoice points.

    Resolved through `site_base_url()` rather than a hardcoded host, which is
    the other half of what was wrong here: this module was the only sender
    naming gigsfill.com literally, so a staging run mailed production links.
    """
    try:
        from backend.email_service import site_base_url
        site = site_base_url()
    except Exception:
        site = "https://gigsfill.com"
    return (f"{site}/app/venue-create-gigs.html"
            f"?venue_id={int(venue_id)}&tab=payments")


def _invoice_vars(db, invoice, extra=None):
    lines = invoice_lines(db, invoice["id"])
    n = len(lines) or int(invoice["fee_count"] or 0)
    v = {
        "venue_name": db.execute(text("SELECT venue_name FROM venues WHERE id = :v"),
                                 {"v": invoice["venue_id"]}).scalar() or "your venue",
        "period_label": _period_label(invoice["period_start"]),
        "amount": _money(invoice["amount_cents"]),
        "fee_count": str(n),
        "fee_plural": "" if n == 1 else "s",
        "line_items": _line_items_html(lines),
        "charged_on": _now_dt().strftime("%B %d, %Y"),
        "max_attempts": str(MAX_ATTEMPTS),
        # BUG FIX (2026-12-16): both of these pointed at
        # /app/venue-payments.html, which has NEVER existed -- a hard 404 from
        # the one button on an invoice email, and worst on
        # `self_pay_invoice_failed`, where the whole message is "your card did
        # not go through, go fix it". Payments is a TAB on the venue calendar,
        # the same shape as Email Center and Showcases, and three sibling
        # senders already spell it correctly (venue_digest, showcase_booking,
        # routes/gigs' suspension notice). The venue_id is NOT optional:
        # venue-create-gigs.html errors out without one.
        "billing_url": _payments_url(invoice["venue_id"]),
        "payments_url": _payments_url(invoice["venue_id"]),
        "descriptor": _descriptor_text(invoice),
        # Exactly one of these is set by the caller. render_template has no
        # inverted {{^var}} block, and teaching the shared renderer a new
        # syntax that 67 templates would inherit is not worth one email.
        "suspended": "",
        "retrying": "",
    }
    v.update(extra or {})
    return v


# ──────────────────────────────────────────────────────────────────────
# Building invoices
# ──────────────────────────────────────────────────────────────────────

def accrued_fees(db, end_exclusive, venue_id=None):
    """Every self-pay fee owed and not yet on an invoice, by venue.

    Deliberately NOT bounded below by period_start: a fee left behind
    because its month fell under the minimum is still owed, and belongs on
    the next invoice. The backlog is defined by `self_pay_invoice_id IS
    NULL`, not by a date window.
    """
    sql = """
        SELECT g.venue_id        AS venue_id,
               t.id              AS txn_id,
               t.venue_charge_cents AS fee_cents
          FROM transactions t
          JOIN gigs g ON g.id = t.gig_id
         WHERE t.transaction_type = 'self_pay_fee'
           AND t.status = 'fee_accrued'
           AND t.self_pay_invoice_id IS NULL
           AND t.venue_charge_cents > 0
           AND t.created_at < :end_exclusive
    """
    params = {"end_exclusive": end_exclusive}
    if venue_id is not None:
        sql += " AND g.venue_id = :vid"
        params["vid"] = venue_id
    sql += " ORDER BY g.venue_id, t.id"

    by_venue = {}
    for r in db.execute(text(sql), params).mappings().all():
        by_venue.setdefault(r["venue_id"], []).append(
            {"txn_id": r["txn_id"], "fee_cents": int(r["fee_cents"] or 0)})
    return by_venue


def build_invoices(db, today=None, venue_id=None, min_invoice_cents=None):
    """Sweep accrued fees into one open invoice per venue.

    Returns a list of dicts describing what happened, including the venues
    skipped under the minimum — a silent skip is indistinguishable from a
    bug when someone asks why a venue was not billed.
    """
    period_start, period_end, end_exclusive = billing_period(today)
    if min_invoice_cents is None:
        min_invoice_cents = read_settings(db)["min_invoice_cents"]

    results = []
    for vid, fees in accrued_fees(db, end_exclusive, venue_id).items():
        total = sum(f["fee_cents"] for f in fees)
        if total < min_invoice_cents:
            results.append({
                "venue_id": vid, "status": "rolled_forward",
                "amount_cents": total, "fee_count": len(fees),
                "reason": f"under the ${min_invoice_cents/100:,.2f} minimum",
            })
            logger.info(
                "[SelfPayBilling] venue %s: $%.2f across %d fee(s) rolls "
                "forward — under the $%.2f minimum",
                vid, total / 100, len(fees), min_invoice_cents / 100)
            continue

        existing = db.execute(
            text("SELECT id, status FROM self_pay_invoices "
                 "WHERE venue_id = :vid AND period_start = :ps AND period_end = :pe"),
            {"vid": vid, "ps": period_start, "pe": period_end},
        ).mappings().first()
        if existing:
            # The unique index makes a double-bill impossible; this just
            # turns the collision into a readable result instead of an
            # IntegrityError out of a scheduler thread.
            results.append({"venue_id": vid, "status": "already_invoiced",
                            "invoice_id": existing["id"],
                            "amount_cents": total, "fee_count": len(fees)})
            continue

        db.execute(
            text("""INSERT INTO self_pay_invoices
                        (venue_id, period_start, period_end, fee_count,
                         amount_cents, status, created_at)
                    VALUES (:vid, :ps, :pe, :n, :amt, 'open', :now)"""),
            {"vid": vid, "ps": period_start, "pe": period_end,
             "n": len(fees), "amt": total, "now": _utcnow()},
        )
        inv_id = db.execute(
            text("SELECT id FROM self_pay_invoices WHERE venue_id = :vid "
                 "AND period_start = :ps AND period_end = :pe"),
            {"vid": vid, "ps": period_start, "pe": period_end},
        ).scalar()

        db.execute(
            text("UPDATE transactions SET self_pay_invoice_id = :inv, "
                 "status = 'invoiced' WHERE id IN :ids")
            .bindparams(bindparam("ids", expanding=True)),
            {"inv": inv_id, "ids": [f["txn_id"] for f in fees]},
        )
        db.commit()
        logger.info("[SelfPayBilling] venue %s: invoice #%s built — $%.2f "
                    "across %d booking(s) for %s..%s",
                    vid, inv_id, total / 100, len(fees), period_start, period_end)
        results.append({"venue_id": vid, "status": "invoiced",
                        "invoice_id": inv_id, "amount_cents": total,
                        "fee_count": len(fees),
                        "period_start": period_start, "period_end": period_end})
    return results


# ──────────────────────────────────────────────────────────────────────
# Charging
# ──────────────────────────────────────────────────────────────────────

def due_invoices(db, now=None, venue_id=None):
    """Open invoices whose next attempt is due.

    A never-attempted invoice is due immediately; a failed one waits
    RETRY_AFTER_HOURS so a declined card is not hammered.
    """
    now = now or _now_dt()
    cutoff = (now - timedelta(hours=RETRY_AFTER_HOURS)).strftime(_TS)
    sql = """
        SELECT * FROM self_pay_invoices
         WHERE status = 'open'
           AND attempts < :max_attempts
           AND (last_attempt_at IS NULL OR last_attempt_at <= :cutoff)
    """
    params = {"max_attempts": MAX_ATTEMPTS, "cutoff": cutoff}
    if venue_id is not None:
        sql += " AND venue_id = :vid"
        params["vid"] = venue_id
    sql += " ORDER BY id"
    return db.execute(text(sql), params).mappings().all()


def _venue_card(db, venue_id):
    return db.execute(
        text("SELECT stripe_customer_id, stripe_payment_method_id "
             "FROM entity_payment_settings "
             "WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id},
    ).mappings().first()


def charge_invoice(db, invoice, stripe=None):
    """Charge one invoice. Returns (ok: bool, reason: str).

    `stripe` is injected so tests drive the failure paths without a
    network call; production passes the configured module.
    """
    inv_id = invoice["id"]
    venue_id = invoice["venue_id"]
    amount = int(invoice["amount_cents"] or 0)
    attempts = int(invoice["attempts"] or 0)

    if amount <= 0:
        _void(db, inv_id, "zero amount")
        return False, "zero amount"

    card = _venue_card(db, venue_id)
    if not card or not card["stripe_payment_method_id"]:
        return _fail(db, invoice, "No payment card on file")

    if stripe is None:
        return _fail(db, invoice, "Stripe is not configured")

    # Without this the charge lands on the venue's card as a bare
    # "GIGSFILL" with nothing to reconcile — the exact problem the
    # statement_descriptor module exists to prevent. Best-effort: a
    # labelling failure must never block a charge.
    _desc_kwargs = {}
    try:
        from backend.services import statement_descriptor
        suffix = statement_descriptor.for_self_pay_invoice(invoice["period_start"])
        if suffix:
            _desc_kwargs["statement_descriptor_suffix"] = suffix
    except Exception as e:
        logger.warning("[SelfPayBilling] invoice #%s: statement descriptor "
                       "skipped — %s", inv_id, e)

    try:
        from backend.services import ach as _ach_pmt
        pi = stripe.PaymentIntent.create(
            amount=amount,
            currency="usd",
            customer=card["stripe_customer_id"],
            payment_method=card["stripe_payment_method_id"],
            # 2026-11-20: see services/ach.payment_method_types -- omitting
            # this defaults the intent to card-only and refuses a bank
            # account the venue was allowed to attach.
            payment_method_types=_ach_pmt.payment_method_types(db),
            off_session=True,
            confirm=True,
            # Attempt-scoped, for the same reason the gig charge's key is:
            # a retry must be a fresh PaymentIntent, not a replay of the
            # cached decline.
            idempotency_key=f"selfpay_invoice_{inv_id}_attempt_{attempts + 1}",
            metadata={"self_pay_invoice_id": str(inv_id),
                      "venue_id": str(venue_id),
                      "platform": "gigsfill"},
            description=(f"GigsFill platform fees — "
                         f"{invoice['period_start']} to {invoice['period_end']}"),
            **_desc_kwargs,
        )
    except Exception as e:
        return _fail(db, invoice, str(e)[:400])

    status = getattr(pi, "status", None)
    if status != "succeeded":
        return _fail(db, invoice, f"PaymentIntent status {status!r}")

    db.execute(
        text("""UPDATE self_pay_invoices
                   SET status = 'paid', paid_at = :now, attempts = :n,
                       last_attempt_at = :now, failure_reason = NULL,
                       stripe_payment_intent_id = :pi
                 WHERE id = :id"""),
        {"now": _utcnow(), "n": attempts + 1, "pi": getattr(pi, "id", None),
         "id": inv_id},
    )
    db.execute(
        text("UPDATE transactions SET status = 'paid', processed_at = :now "
             "WHERE self_pay_invoice_id = :id"),
        {"now": _utcnow(), "id": inv_id},
    )
    # Paying clears a suspension this billing caused. It deliberately does
    # not clear one set for any other reason — a venue suspended over a
    # failed gig charge has a different problem and a different fix.
    db.execute(
        text("""UPDATE venues
                   SET payment_status = 'active',
                       payment_suspended_at = NULL,
                       payment_suspension_reason = NULL
                 WHERE id = :vid AND payment_status = 'suspended'
                   AND COALESCE(payment_suspension_reason, '') LIKE 'Self-pay%'"""),
        {"vid": venue_id},
    )
    db.commit()
    logger.info("[SelfPayBilling] invoice #%s PAID — venue %s, $%.2f (PI %s)",
                inv_id, venue_id, amount / 100, getattr(pi, "id", None))
    _notify_venue(db, venue_id, "self_pay_invoice_paid",
                  _invoice_vars(db, invoice))
    return True, "paid"


def _descriptor_text(invoice):
    """What the venue will actually see on the statement, prefix included."""
    try:
        from backend.services import statement_descriptor as sd
        suffix = sd.for_self_pay_invoice(invoice["period_start"])
        return f"{sd.configured_prefix()} {suffix}".strip() if suffix \
            else sd.configured_prefix()
    except Exception:
        return "GIGSFILL"


def _fail(db, invoice, reason):
    """Record a failed attempt; suspend the venue once they run out."""
    inv_id = invoice["id"]
    venue_id = invoice["venue_id"]
    n = int(invoice["attempts"] or 0) + 1
    final = n >= MAX_ATTEMPTS

    db.execute(
        text("""UPDATE self_pay_invoices
                   SET status = :st, attempts = :n, last_attempt_at = :now,
                       failure_reason = :why
                 WHERE id = :id"""),
        {"st": "failed" if final else "open", "n": n, "now": _utcnow(),
         "why": reason, "id": inv_id},
    )
    if final:
        db.execute(
            text("""UPDATE venues
                       SET payment_status = 'suspended',
                           payment_suspended_at = :now,
                           payment_suspension_reason = :why
                     WHERE id = :vid"""),
            {"now": _utcnow(), "vid": venue_id,
             "why": f"Self-pay platform fees unpaid: {reason}"[:400]},
        )
        logger.error("[SelfPayBilling] invoice #%s FAILED FINAL (%d/%d) venue=%s "
                     "amount=$%.2f reason=%s — venue suspended",
                     inv_id, n, MAX_ATTEMPTS, venue_id,
                     int(invoice["amount_cents"] or 0) / 100, reason)
    else:
        logger.warning("[SelfPayBilling] invoice #%s attempt %d/%d failed "
                       "venue=%s reason=%s", inv_id, n, MAX_ATTEMPTS,
                       venue_id, reason)
    db.commit()

    variables = _invoice_vars(db, invoice, {
        "reason": reason,
        "attempt": str(n),
        "suspended": "1" if final else "",
        "retrying": "" if final else "1",
    })
    _notify_venue(db, venue_id, "self_pay_invoice_failed", variables)
    if final:
        _alert_admin(db, invoice, reason)
    return False, reason


def _alert_admin(db, invoice, reason):
    """Final failure is the one case an operator has to know about: a venue
    has just been pulled off the site over money."""
    try:
        from backend.services.system_alerts import (record_alert,
                                                    SEVERITY_CRITICAL)
        # record_alert takes a raw DBAPI connection, which is what the
        # session is holding underneath. (Its docstring points at a
        # record_alert_sa() for SQLAlchemy callers; no such function
        # exists — checked 2026-11-10.)
        raw = db.connection().connection
        record_alert(
            raw,
            alert_type="self_pay_billing_failed",
            severity=SEVERITY_CRITICAL,
            message=(f"Self-pay venue {invoice['venue_id']} suspended — "
                     f"{_money(invoice['amount_cents'])} unpaid for "
                     f"{_period_label(invoice['period_start'])}"),
            details=reason,
        )
    except Exception as e:
        logger.warning("[SelfPayBilling] admin alert failed: %s", e)


def _void(db, invoice_id, reason):
    """Cancel an invoice and return its fees to the backlog."""
    db.execute(
        text("UPDATE transactions SET status = 'fee_accrued', "
             "self_pay_invoice_id = NULL WHERE self_pay_invoice_id = :id"),
        {"id": invoice_id},
    )
    db.execute(
        text("UPDATE self_pay_invoices SET status = 'void', notes = :why "
             "WHERE id = :id"),
        {"id": invoice_id, "why": reason},
    )
    db.commit()
    logger.info("[SelfPayBilling] invoice #%s voided — %s; its fees return "
                "to the backlog", invoice_id, reason)


def void_invoice(db, invoice_id, reason="voided by admin"):
    """Public entry point for the admin 'void' action."""
    row = db.execute(
        text("SELECT status FROM self_pay_invoices WHERE id = :id"),
        {"id": invoice_id},
    ).mappings().first()
    if not row:
        return False, "no such invoice"
    if row["status"] == "paid":
        return False, "a paid invoice cannot be voided — refund it in Stripe"
    _void(db, invoice_id, reason)
    return True, "voided"


# ──────────────────────────────────────────────────────────────────────
# The job
# ──────────────────────────────────────────────────────────────────────

def _stripe_or_none(db):
    try:
        import stripe
    except ImportError:
        return None
    key = db.execute(
        text("SELECT setting_value FROM platform_settings "
             "WHERE setting_key = 'admin_stripe_secret_key'")
    ).scalar()
    if not key:
        return None
    stripe.api_key = key
    return stripe


def run_billing(db, today=None, venue_id=None, force=False, stripe=None):
    """Build this period's invoices (on the billing day) and charge what's due.

    `force` builds regardless of the day — the admin "Bill now" button and
    the tests. Charging always runs: a retry must not have to wait for the
    first of the month.
    """
    today = today or date.today()
    cfg = read_settings(db)
    out = {"built": [], "charged": [], "enabled": cfg["enabled"],
           "billing_day": cfg["billing_day"]}

    if not cfg["enabled"] and not force:
        logger.info("[SelfPayBilling] disabled by setting — fees keep accruing")
        return out

    if force or is_billing_day(today, cfg["billing_day"]):
        out["built"] = build_invoices(
            db, today=today, venue_id=venue_id,
            min_invoice_cents=cfg["min_invoice_cents"])

    if stripe is None:
        stripe = _stripe_or_none(db)
    for inv in due_invoices(db, venue_id=venue_id):
        ok, reason = charge_invoice(db, inv, stripe=stripe)
        out["charged"].append({"invoice_id": inv["id"], "venue_id": inv["venue_id"],
                               "amount_cents": inv["amount_cents"],
                               "ok": ok, "reason": reason})
    return out
