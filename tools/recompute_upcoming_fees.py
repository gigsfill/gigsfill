#!/usr/bin/env python
"""Re-apply the current platform fee settings to gigs that haven't been charged.

Run this after changing `platform_fee_venue_percent`, `platform_fee_artist_percent`,
`platform_min_fee` or `platform_max_fee`, so bookings that are still pending
reflect what the platform now charges.

**Past gigs are never touched.** Two separate guards:

  1. This script only selects parent transactions with status `scheduled` and a
     gig date of today or later.
  2. `_recompute_gig_fees()` itself refuses any parent that is not `scheduled`
     and logs the refusal — real money has moved or is committed on those.

Fees are deliberately snapshotted at booking time, so this is a manual,
explicit action rather than something the payout sweep does on its own: a venue
that booked under one rate should not silently be charged another because the
rate changed the week before the show. Re-applying is safe when the change
favours both sides (a lower fee, or a side moving to free); think twice when it
does not.

    python tools/recompute_upcoming_fees.py            # dry run, changes nothing
    python tools/recompute_upcoming_fees.py --apply     # commit the changes
"""
import argparse
import sys

sys.path.insert(0, "/opt/gigsfill")

from sqlalchemy import text  # noqa: E402

from backend.db import SessionLocal  # noqa: E402
from backend.routes.gigs import _recompute_gig_fees  # noqa: E402


SELECT_CANDIDATES = """
    SELECT g.id AS gig_id, g.date, t.id AS txn_id,
           t.amount_cents, t.venue_charge_cents, t.commission_cents
      FROM transactions t
      JOIN gigs g ON g.id = t.gig_id
     WHERE COALESCE(t.transaction_type, 'single') IN ('venue_charge', 'single')
       AND t.status = 'scheduled'
       AND g.date >= date('now')
     ORDER BY g.date
"""

SNAPSHOT = """
    SELECT id, transaction_type, status, amount_cents, venue_charge_cents,
           artist_payout_cents, commission_cents
      FROM transactions WHERE gig_id = :g ORDER BY id
"""


def _money(cents):
    return f"${(cents or 0) / 100:,.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="commit the recomputed fees (default is a dry run)")
    args = ap.parse_args()

    db = SessionLocal()
    settings = {r[0]: r[1] for r in db.execute(text(
        "SELECT setting_key, setting_value FROM platform_settings "
        "WHERE setting_key LIKE 'platform_fee%' "
        "   OR setting_key IN ('platform_min_fee', 'platform_max_fee')"
    )).fetchall()}
    print("current settings:")
    for k in sorted(settings):
        print(f"   {k} = {settings[k]}")
    print()

    rows = db.execute(text(SELECT_CANDIDATES)).mappings().all()
    if not rows:
        print("nothing to do — no uncharged transactions on upcoming gigs.")
        db.close()
        return

    print(f"{len(rows)} gig(s) with an uncharged parent transaction:\n")
    changed = 0
    for r in rows:
        before = [dict(x) for x in db.execute(text(SNAPSHOT), {"g": r["gig_id"]}).mappings().all()]
        _recompute_gig_fees(db, r["gig_id"])
        after = [dict(x) for x in db.execute(text(SNAPSHOT), {"g": r["gig_id"]}).mappings().all()]

        diffs = []
        for b, a in zip(before, after):
            for field in ("venue_charge_cents", "artist_payout_cents", "commission_cents"):
                if (b.get(field) or 0) != (a.get(field) or 0):
                    diffs.append(f"       txn #{b['id']} ({b['transaction_type']}) "
                                 f"{field[:-6]}: {_money(b.get(field))} -> {_money(a.get(field))}")
        print(f"  gig {r['gig_id']}  {r['date']}  pay {_money(r['amount_cents'])}")
        if diffs:
            print("\n".join(diffs))
            changed += 1
        else:
            print("       already matches current settings")

    if args.apply:
        db.commit()
        print(f"\ncommitted — {changed} gig(s) changed.")
    else:
        db.rollback()
        print(f"\nDRY RUN — nothing written. {changed} gig(s) would change. "
              f"Re-run with --apply to commit.")
    db.close()


if __name__ == "__main__":
    main()
