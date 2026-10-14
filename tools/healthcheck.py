#!/usr/bin/env python
"""Read-only health check that calls the domain code directly.

An HTTP harness can stay green while the thing it is meant to watch is
broken, because the interesting paths are reached only by requests that
write — and a monitor must never write. So this imports the real modules and
asks them the same questions production asks, without touching the database,
the mail transport or Stripe.

    python tools/healthcheck.py           # human output, exit 1 on failure
    python tools/healthcheck.py --quiet   # only failures (for cron)

**Read-only by construction**: it opens a session but never commits, sends no
mail, and calls nothing that mutates. Prove it can fail before trusting it —
change a fee setting in the admin UI and run it again; FEES should go red.
"""
import argparse
import sys

sys.path.insert(0, "/opt/gigsfill")

# The services get their environment from /opt/gigsfill/.env via systemd's
# EnvironmentFile; a plain shell does not. Without this the Zoho credentials
# are absent here and MAIL reports a failure that is not real — which is
# exactly what happened on 2026-10-14, when a genuine 40-hour mail outage was
# sitting behind a check that cried wolf. A monitor that is wrong when healthy
# is worse than no monitor.
try:
    from dotenv import load_dotenv
    load_dotenv("/opt/gigsfill/.env")
except Exception:
    pass

RESULTS = []


def check(name):
    def wrap(fn):
        def run():
            try:
                detail = fn()
                RESULTS.append((True, name, detail or "ok"))
            except AssertionError as e:
                RESULTS.append((False, name, str(e) or "assertion failed"))
            except Exception as e:
                RESULTS.append((False, name, f"{type(e).__name__}: {e}"))
        run.__name__ = fn.__name__
        return run
    return wrap


def _settings(db):
    from sqlalchemy import text
    return {r[0]: r[1] for r in db.execute(text(
        "SELECT setting_key, setting_value FROM platform_settings "
        "WHERE setting_key LIKE 'platform_fee%' "
        "   OR setting_key IN ('platform_min_fee', 'platform_max_fee')")).fetchall()}


@check("FEES — the arithmetic production charges from")
def fees():
    from backend.db import SessionLocal
    from backend.services import platform_fees as pf
    db = SessionLocal()
    try:
        s = _settings(db)
    finally:
        db.close()
    v_pct, a_pct = pf.resolve_percents(s)
    lo, hi = pf.bounds_cents(s)
    # Whatever the configuration, these must hold:
    for dollars in (0, 50, 100, 250, 600, 1000, 5000):
        venue, artist = pf.compute(dollars * 100, s)
        total = venue + artist
        if v_pct + a_pct > 0:
            assert total >= lo, f"${dollars}: total ${total/100} below floor ${lo/100}"
            if hi:
                assert total <= hi, f"${dollars}: total ${total/100} above cap ${hi/100}"
        assert venue >= 0 and artist >= 0, f"${dollars}: negative fee"
    # the derived total must equal the two sides, or ~20 legacy readers lie
    derived = float(s.get("platform_fee_percent", 0))
    assert abs(derived - (v_pct + a_pct)) < 0.001, (
        f"platform_fee_percent={derived} != venue {v_pct} + artist {a_pct}")
    cap = f", cap ${hi/100:.0f}" if hi else ", no cap"
    return f"venue {v_pct}% / artist {a_pct}%, floor ${lo/100:.0f}{cap}"


@check("MAIL — the platform can actually send")
def mail():
    """Checks the thing that broke, not a thing near it.

    Checking the Zoho transport alone was not enough: on 2026-10-13 the
    transport was configured and working the whole time, and mail was still
    completely off, because `EmailService.enabled` — a separate gate, keyed
    off an SMTP password the HTTPS transport never reads — was False. Every
    send through it was dropped for 40 hours, including four signup
    verifications. So this asserts the gate the sending code actually
    consults, and only then the transport underneath it.
    """
    from backend.db import SessionLocal
    from backend.email_service import EmailService, transport_needs_password
    from backend.services import zoho_mail

    db = SessionLocal()
    try:
        svc = EmailService(db)
        enabled, user, has_pw = svc.enabled, svc.smtp_username, bool(svc.smtp_password)
    finally:
        db.close()

    assert enabled, (
        f"EmailService is DISABLED — every email is being dropped. "
        f"username={user or '(none)'} password_set={has_pw} "
        f"zoho_configured={not transport_needs_password()}. A configured Zoho "
        f"with a blank password must still be enabled; see "
        f"email_service.transport_needs_password()")

    assert zoho_mail.is_configured(), "Zoho transport not configured — sends would fail"
    names = []
    for acct in zoho_mail.transport.accounts():
        acct.resolve()
        assert acct.account_id, f"account {acct.name!r} did not resolve"
        names.append(acct.name)
    assert names, "no sending identities at all"
    return (f"EmailService enabled as {user}; {len(names)} identities: "
            f"{', '.join(names)}")


@check("TEMPLATES — every file template reached the database")
def templates():
    from sqlalchemy import text
    from backend.db import SessionLocal
    from backend.email_templates import TEMPLATES
    db = SessionLocal()
    try:
        have = {r[0] for r in db.execute(
            text("SELECT template_key FROM email_templates")).fetchall()}
    finally:
        db.close()
    missing = sorted(set(TEMPLATES) - have)
    assert not missing, f"not synced to the DB: {missing[:5]}"
    return f"{len(TEMPLATES)} templates present"


@check("BOOKINGS — no uncharged gig disagrees with current settings")
def bookings():
    from sqlalchemy import text
    from backend.db import SessionLocal
    from backend.services import platform_fees as pf
    db = SessionLocal()
    try:
        s = _settings(db)
        rows = db.execute(text("""
            SELECT t.id, t.amount_cents, t.venue_charge_cents, t.commission_cents
              FROM transactions t JOIN gigs g ON g.id = t.gig_id
             WHERE t.status = 'scheduled'
               AND COALESCE(t.transaction_type,'single') IN ('venue_charge','single')
               AND g.date >= date('now')
        """)).mappings().all()
    finally:
        db.close()
    drift = []
    for r in rows:
        venue, artist = pf.compute(r["amount_cents"] or 0, s)
        if (r["commission_cents"] or 0) != venue + artist:
            drift.append(f"txn {r['id']}: recorded ${r['commission_cents']/100:.2f} "
                         f"vs current ${(venue+artist)/100:.2f}")
    assert not drift, "; ".join(drift[:3]) + " — run tools/recompute_upcoming_fees.py"
    return f"{len(rows)} uncharged gig(s), all matching"


@check("SESSIONS — the signing key round-trips")
def sessions():
    from backend.routes.auth import create_session_token, verify_session_token
    assert verify_session_token(create_session_token(1)) == 1, "token did not round-trip"
    return "sign/verify ok"


@check("DATABASE — readable and intact")
def database():
    from sqlalchemy import text
    from backend.db import SessionLocal
    db = SessionLocal()
    try:
        assert db.execute(text("PRAGMA integrity_check")).scalar() == "ok", "integrity_check failed"
        users = db.execute(text("SELECT COUNT(*) FROM users")).scalar()
        assert users > 0, "no users — wrong database?"
    finally:
        db.close()
    return f"integrity ok, {users} users"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true", help="print only failures")
    args = ap.parse_args()

    for fn in (fees, mail, templates, bookings, sessions, database):
        fn()

    failed = [r for r in RESULTS if not r[0]]
    for ok, name, detail in RESULTS:
        if ok and args.quiet:
            continue
        print(f"  {'PASS' if ok else 'FAIL'}  {name}\n          {detail}")
    if failed:
        print(f"\n  {len(failed)} of {len(RESULTS)} checks FAILED")
        return 1
    if not args.quiet:
        print(f"\n  all {len(RESULTS)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
