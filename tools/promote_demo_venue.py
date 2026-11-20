#!/usr/bin/env python
"""Turn a demo venue into a real one, for a business that has said yes.

The inverse of `make_demo_venue.py`. That tool fabricates a venue's own
room so an owner can look at it instead of imagining it; this one hands
the room over once they agree, and the hand-over is the dangerous half.
Flipping `is_test` alone does not do it: the demo's whole job was to look
lived-in, so everything invented to make it look that way would become a
claim about a real business the moment the flag came off.

WHAT GETS UNDONE, and why each one matters once the venue is public:

  * Gigs. Every night on a demo calendar was invented. The booked ones
    name placeholder acts -- "Bon Jovi (Fake Artist)" -- which a public
    calendar renders as a band that played there. The open ones are worse:
    `is_test = 0` puts them in public gig search and in the daily open-gig
    digest to real artists in range, so a real act can book a date the
    venue never offered, and the venue owes a real band real money.

  * `pro_certified`. This is not a badge. The checkbox behind it is a
    representation and warranty that the venue holds active ASCAP / BMI /
    SESAC / GMR licenses, and it publishes "Status: PRO Certified" on the
    public profile (venue-profile-v2.js:354). Nobody can give that
    warranty on a venue's behalf. Cleared, for them to tick themselves.

  * Preferred artists. The placeholder acts are seeded onto My Artists as
    `approved` so the tab does not read (0), and `make_demo_venue.py` adds
    the platform owner's own bands as well, so the mockup can be exercised
    end to end. Approved means "books without asking" -- a standing
    permission the real owner never granted.

  * Venue reviews not attached to a gig. A rating earned at a gig stays.
    One typed to see what the stars look like is a fabricated review of a
    real business, and it sets `avg_rating` on their public page.

  * The demo Stripe ids (`pm_DEMO_..._NOT_REAL` and the customer created
    beside it). Deliberately fake in the demo, because the suspension
    guard only checks the column is non-empty. Left in place they are a
    live venue's payment configuration, and the monthly self-pay sweep
    would eventually try to charge one.

  * The faked setup gates. `make_demo_venue.py` writes `onboarding_visits`
    rows and a `venue_tax_settings` row so the checklist does not block
    the Add Gig modal in a demo. Removing them restores the real first
    run, which is what should greet the new owner: the checklist walks
    them through Payments (mandatory -- the card the monthly fee is
    charged to) and Tax Settings (whether they require a W-9), and while
    it is incomplete `venue-payment-guard.js` defers to it instead of
    showing "Venue Suspended".

WHAT IS KEPT, deliberately: the profile (address, description, website,
Instagram, photos), the timezone, the pay rate card and default pay, the
billing mode and its history, and the uploaded media. Those are either
the venue's own facts or settings agreed with them -- that is why the
mockup was worth showing.

Dry run by default. Nothing is written without --apply.

    python tools/promote_demo_venue.py --venue-id 19
    python tools/promote_demo_venue.py --venue-id 19 --apply
    python tools/promote_demo_venue.py --venue-id 19 --apply --keep-owner-bands
"""
import argparse
import sys

sys.path.insert(0, "/opt/gigsfill")

from sqlalchemy import text  # noqa: E402

from backend.db import SessionLocal  # noqa: E402


def mask(v):
    """Never print a whole id -- these are account identifiers."""
    s = str(v or "")
    return (s[:8] + "…") if len(s) > 8 else (s or "(empty)")


def survey(db, vid):
    """Everything about this venue that stops being private when the flag drops."""
    v = db.execute(text(
        "SELECT id, venue_name, city, state, user_id, COALESCE(is_test,0) AS is_test, "
        "       COALESCE(pro_certified,0) AS pro_certified, payment_status, "
        "       avg_rating, review_count, deleted_at "
        "  FROM venues WHERE id = :v"), {"v": vid}).mappings().first()
    if not v:
        return None
    out = dict(v)

    out["gigs"] = db.execute(text(
        "SELECT g.id, g.date, g.status, "
        "       (SELECT COUNT(*) FROM gig_slots s WHERE s.gig_id = g.id "
        "          AND s.artist_id IS NOT NULL) AS held "
        "  FROM gigs g WHERE g.venue_id = :v ORDER BY g.date"),
        {"v": vid}).mappings().all()
    out["open_future"] = db.execute(text(
        "SELECT COUNT(*) FROM gigs WHERE venue_id = :v AND status = 'open' "
        "   AND date >= date('now')"), {"v": vid}).scalar()
    out["fake_booked"] = db.execute(text(
        "SELECT COUNT(*) FROM gig_slots s JOIN gigs g ON g.id = s.gig_id "
        "  JOIN artists a ON a.id = s.artist_id "
        " WHERE g.venue_id = :v AND COALESCE(a.is_test,0) = 1"), {"v": vid}).scalar()

    # Preferred acts, split by what each one is: a placeholder, one of the
    # platform owner's own bands, or a real act the venue chose.
    out["pref"] = db.execute(text(
        "SELECT p.artist_id, a.name, COALESCE(a.is_test,0) AS is_test, "
        "       CASE WHEN LOWER(CAST(u.is_admin AS TEXT)) IN ('true','1') "
        "            THEN 1 ELSE 0 END AS owner_band "
        "  FROM preferred_artists p "
        "  LEFT JOIN artists a ON a.id = p.artist_id "
        "  LEFT JOIN users u ON u.id = a.user_id "
        " WHERE p.venue_id = :v ORDER BY p.artist_id"), {"v": vid}).mappings().all()

    out["reviews_no_gig"] = db.execute(text(
        "SELECT id, rating, COALESCE(review_text,'') AS review_text, created_at "
        "  FROM venue_reviews WHERE venue_id = :v AND gig_id IS NULL"),
        {"v": vid}).mappings().all()

    out["pay"] = db.execute(text(
        "SELECT stripe_customer_id, stripe_payment_method_id "
        "  FROM entity_payment_settings "
        " WHERE entity_type = 'venue' AND entity_id = :v"), {"v": vid}).mappings().first()

    out["visits"] = [r[0] for r in db.execute(text(
        "SELECT task_key FROM onboarding_visits "
        " WHERE entity_type = 'venue' AND entity_id = :v"), {"v": vid}).fetchall()]
    out["tax_row"] = db.execute(text(
        "SELECT COUNT(*) FROM venue_tax_settings WHERE venue_id = :v"), {"v": vid}).scalar()
    out["owner_row"] = db.execute(text(
        "SELECT COUNT(*) FROM entity_users WHERE entity_type = 'venue' "
        "   AND entity_id = :v AND user_id = :u"),
        {"v": vid, "u": v["user_id"]}).scalar()
    out["owner_email"] = db.execute(text(
        "SELECT email FROM users WHERE id = :u"), {"u": v["user_id"]}).scalar()
    out["slug"] = db.execute(text(
        "SELECT slug FROM vanity_urls WHERE entity_type = 'venue' AND entity_id = :v"),
        {"v": vid}).scalar()
    return out


def report(s, keep_owner_bands):
    print(f"\n  {s['venue_name']}  (venue #{s['id']}, {s['city']}, {s['state']})")
    print(f"    owner account : #{s['user_id']}  {s['owner_email']}")
    print(f"    is_test       : {s['is_test']}")
    print(f"    payment_status: {s['payment_status']}")

    print(f"\n    gigs to delete: {len(s['gigs'])}"
          f"   ({s['fake_booked']} held by placeholder acts, "
          f"{s['open_future']} open and in the future)")
    for g in s["gigs"]:
        print(f"      #{g['id']:<5} {g['date']}  {g['status']:<9}"
              f"{'  (placeholder act)' if g['held'] else ''}")

    drop = [p for p in s["pref"]
            if p["is_test"] or (p["owner_band"] and not keep_owner_bands)]
    keep = [p for p in s["pref"] if p not in drop]
    print(f"\n    preferred acts: {len(s['pref'])} -> dropping {len(drop)}")
    for p in s["pref"]:
        why = ("placeholder" if p["is_test"]
               else "platform owner's band" if p["owner_band"] else "real act")
        verb = "DROP" if p in drop else "keep"
        print(f"      {verb}  {str(p['name'])[:38]:<38} ({why})")
    if keep:
        print(f"      -> {len(keep)} kept, still approved to book without asking")

    print(f"\n    pro_certified : {s['pro_certified']}"
          f"{'  -> clearing (a warranty only the venue can give)' if s['pro_certified'] else ''}")
    print(f"    reviews w/o a gig: {len(s['reviews_no_gig'])}"
          f"   (rating now {s['avg_rating']} / {int(s['review_count'] or 0)})")
    for r in s["reviews_no_gig"]:
        txt = (r["review_text"] or "")[:40] or "(no text)"
        print(f"      DROP  #{r['id']}  {r['rating']}*  {txt}   {r['created_at']}")

    p = s["pay"] or {}
    print(f"\n    stripe customer: {mask(p.get('stripe_customer_id'))}"
          f"    payment method: {mask(p.get('stripe_payment_method_id'))}")
    print(f"    faked setup gates: {len(s['visits'])} onboarding visit(s)"
          f"{', venue_tax_settings row' if s['tax_row'] else ''}")
    print(f"    entity_users owner row: {'present' if s['owner_row'] else 'MISSING -> adding'}")
    print(f"    vanity slug   : {s['slug'] or 'none yet'}")


def apply_changes(db, s, keep_owner_bands):
    from backend.services.gig_cleanup import delete_gig_completely
    vid = s["id"]
    done = []

    for g in s["gigs"]:
        delete_gig_completely(db, g["id"])
    done.append(f"deleted {len(s['gigs'])} gig(s) and every record hanging off them")

    drop_ids = [p["artist_id"] for p in s["pref"]
                if p["is_test"] or (p["owner_band"] and not keep_owner_bands)]
    if drop_ids:
        db.execute(text(
            "DELETE FROM preferred_artists WHERE venue_id = :v "
            f"  AND artist_id IN ({','.join(str(int(i)) for i in drop_ids)})"),
            {"v": vid})
        done.append(f"removed {len(drop_ids)} seeded act(s) from My Artists")

    if s["reviews_no_gig"]:
        db.execute(text(
            "DELETE FROM venue_reviews WHERE venue_id = :v AND gig_id IS NULL"), {"v": vid})
        done.append(f"deleted {len(s['reviews_no_gig'])} review(s) not tied to a gig")

    # Recompute from what is left rather than zeroing: a promoted venue may
    # already carry a genuine review earned at a real gig.
    row = db.execute(text(
        "SELECT COUNT(*) AS n, AVG(rating) AS avg FROM venue_reviews "
        " WHERE venue_id = :v AND COALESCE(is_visible,1) = 1"), {"v": vid}).mappings().first()
    db.execute(text("UPDATE venues SET review_count = :n, avg_rating = :a WHERE id = :v"),
               {"n": int(row["n"] or 0), "a": row["avg"], "v": vid})
    done.append(f"recomputed rating: {int(row['n'] or 0)} review(s), avg {row['avg']}")

    if s["pro_certified"]:
        db.execute(text(
            "UPDATE venues SET pro_certified = 0, pro_certified_at = NULL WHERE id = :v"),
            {"v": vid})
        done.append("cleared pro_certified (PRO licensing warranty)")

    db.execute(text(
        "UPDATE entity_payment_settings SET stripe_customer_id = '', "
        "       stripe_payment_method_id = '' "
        " WHERE entity_type = 'venue' AND entity_id = :v"), {"v": vid})
    done.append("cleared the demo Stripe customer and payment-method ids")

    db.execute(text("DELETE FROM onboarding_visits WHERE entity_type = 'venue' "
                    "  AND entity_id = :v"), {"v": vid})
    db.execute(text("DELETE FROM venue_tax_settings WHERE venue_id = :v"), {"v": vid})
    done.append("restored the real setup checklist (Payments + Tax Settings now ask)")

    if not s["owner_row"]:
        db.execute(text(
            "INSERT INTO entity_users (entity_type, entity_id, user_id, role, "
            "   added_by_user_id, created_at) "
            "VALUES ('venue', :v, :u, 'owner', :u, CURRENT_TIMESTAMP)"),
            {"v": vid, "u": s["user_id"]})
        done.append("added the missing entity_users owner row")

    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = :v"), {"v": vid})
    done.append("is_test = 0 — the venue is now a real, public venue")

    db.commit()
    return done


def audit(db, vid):
    """Assert nothing fabricated survived. Printed, and the exit code."""
    checks = []

    def ck(label, ok, detail=""):
        checks.append((label, bool(ok), detail))

    v = db.execute(text(
        "SELECT COALESCE(is_test,0) AS t, COALESCE(pro_certified,0) AS p, "
        "       avg_rating, review_count FROM venues WHERE id = :v"),
        {"v": vid}).mappings().first()
    ck("is_test is off", v["t"] == 0, f"is_test={v['t']}")
    ck("no PRO warranty claimed", v["p"] == 0, f"pro_certified={v['p']}")

    n = db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"), {"v": vid}).scalar()
    ck("no demo gigs left", n == 0, f"{n} gig(s)")

    n = db.execute(text(
        "SELECT COUNT(*) FROM gig_slots s JOIN gigs g ON g.id = s.gig_id "
        "  JOIN artists a ON a.id = s.artist_id "
        " WHERE g.venue_id = :v AND COALESCE(a.is_test,0) = 1"), {"v": vid}).scalar()
    ck("no placeholder act is booked here", n == 0, f"{n} slot(s)")

    n = db.execute(text(
        "SELECT COUNT(*) FROM preferred_artists p JOIN artists a ON a.id = p.artist_id "
        " WHERE p.venue_id = :v AND COALESCE(a.is_test,0) = 1"), {"v": vid}).scalar()
    ck("no placeholder act on My Artists", n == 0, f"{n} row(s)")

    n = db.execute(text(
        "SELECT COUNT(*) FROM venue_reviews WHERE venue_id = :v AND gig_id IS NULL"),
        {"v": vid}).scalar()
    ck("no review without a gig", n == 0, f"{n} row(s)")

    p = db.execute(text(
        "SELECT COALESCE(stripe_customer_id,'') AS c, "
        "       COALESCE(stripe_payment_method_id,'') AS p "
        "  FROM entity_payment_settings WHERE entity_type='venue' AND entity_id = :v"),
        {"v": vid}).mappings().first() or {"c": "", "p": ""}
    ck("no demo Stripe ids", "DEMO" not in (p["c"] + p["p"]).upper(),
       f"cust={mask(p['c'])} pm={mask(p['p'])}")

    # The owner's own rating must agree with the rows that remain.
    row = db.execute(text(
        "SELECT COUNT(*) AS n FROM venue_reviews WHERE venue_id = :v "
        "   AND COALESCE(is_visible,1) = 1"), {"v": vid}).mappings().first()
    ck("rating matches the surviving reviews",
       int(v["review_count"] or 0) == int(row["n"] or 0),
       f"venues.review_count={int(v['review_count'] or 0)} rows={int(row['n'] or 0)}")

    print("\n    audit:")
    for label, ok, detail in checks:
        print(f"      {'ok  ' if ok else 'FAIL'}  {label:<42} {detail}")
    return all(ok for _, ok, _ in checks)


def consequences(db, vid):
    """What is now true for the public, stated plainly rather than assumed."""
    has_card = db.execute(text(
        "SELECT COALESCE(stripe_payment_method_id,'') <> '' "
        "  FROM entity_payment_settings WHERE entity_type='venue' AND entity_id = :v"),
        {"v": vid}).scalar()
    mode = db.execute(text(
        "SELECT billing_mode FROM venue_payment_overrides WHERE venue_id = :v"),
        {"v": vid}).scalar()
    print("\n    what is true now:")
    print("      · listed in public gig search and the open-gig digest as soon "
          "as a gig is posted")
    print("      · a vanity URL is minted on the next profile view "
          "(ensure_slug_for no longer refuses it)")
    print("      · artist-facing email is no longer redirected to the admin")
    print(f"      · billing mode: {mode or 'full service'}")
    if not has_card:
        print("      · NO CARD ON FILE. /payment-status auto-suspends a real venue")
        print("        with no card, and a suspended venue is hidden from search")
        print("        and the digest. The setup checklist is what asks for it,")
        print("        and the suspension modal stays hidden while that checklist")
        print("        is incomplete. So: the owner must add a card before any")
        print("        gig they post can be seen.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--venue-id", type=int, required=True)
    ap.add_argument("--apply", action="store_true", help="write the changes")
    ap.add_argument("--keep-owner-bands", action="store_true",
                    help="leave the platform owner's own bands on My Artists")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        s = survey(db, args.venue_id)
        if not s:
            print(f"  no venue #{args.venue_id}")
            sys.exit(2)
        if s["deleted_at"]:
            print(f"  venue #{args.venue_id} is deleted")
            sys.exit(2)
        if not s["is_test"] and not args.apply:
            print(f"  venue #{args.venue_id} is already a real venue (is_test = 0)")

        report(s, args.keep_owner_bands)

        if not args.apply:
            print("\n    DRY RUN — nothing written. Re-run with --apply.")
            sys.exit(0)

        print("\n    applying:")
        for line in apply_changes(db, s, args.keep_owner_bands):
            print(f"      · {line}")
        ok = audit(db, args.venue_id)
        consequences(db, args.venue_id)
        print(f"\n    -> {'PROMOTED' if ok else '** AUDIT FAILED — INSPECT BEFORE SHARING **'}")
        sys.exit(0 if ok else 1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
