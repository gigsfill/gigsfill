#!/usr/bin/env python
"""Build a private, fully-usable demo venue to show a real business.

The pitch this exists for: a venue owner looking at a feature list has to
imagine the product. A venue owner looking at *their own room*, with their
own address and their own open Friday nights, does not. The first one built
was Wolfe Canyon Taphouse (formerly 14 Cannons), Westlake Village.

PRIVATE BY CONSTRUCTION. Four separate things have to be true, and three of
them were not true of `is_test` when this was written:

  1. `is_test = 1`  — keeps the venue out of public gig search
     (routes/gigs.py:1503, 1574).
  2. ...and, since 2026-10-14, out of every artist-soliciting email: the
     open-gig blast, the radius blast and the open-gig digest. Before that
     fix `is_test` hid the venue from search while still emailing real
     artists on its behalf — which would have told a venue's own bands about
     gigs that do not exist. See tests/test_test_venue_never_blasts.py.
  3. No vanity slug, so there is no guessable friendly URL.
  4. An account on a domain that receives no mail.

WHY NO PLACEHOLDER ARTISTS. The obvious version of this seeds fake bands so
the calendar looks busy. Don't: `artists` has no `is_test` column, so every
invented band would appear in the public artist directory, and a real artist
browsing would find "Whisky Kick" listed at a venue that never booked them.
An all-open calendar is also the better demo — it is what a venue's first
week on GigsFill actually looks like.

THE SETUP GATES. A new venue meets two blockers before it can be shown:
the onboarding checklist (which *hard-gates the Add Gig modal* —
venue.create-gigs.js:3357) and the payment-suspension guard, which
auto-suspends any venue with no stored payment method
(stripe_connect.py:2812). Both are satisfied here. The payment ids are
deliberately fake and labelled NOT_REAL: the guard only checks the column is
non-empty, every gig created here is open so nothing reaches a charge path,
and Stripe would reject the ids cleanly if it ever saw them.

    python tools/make_demo_venue.py --list
    python tools/make_demo_venue.py --venue wolfe          # idempotent
    python tools/make_demo_venue.py --venue enegren --weeks 8
"""
import argparse
import sys
from datetime import date, timedelta

sys.path.insert(0, "/opt/gigsfill")

from sqlalchemy import text  # noqa: E402

from backend.db import SessionLocal  # noqa: E402
from backend.routes.auth import hash_password  # noqa: E402

# Nights of the week to post, as Python weekday() numbers (0 = Monday).
FRI_SAT = (4, 5)

VENUES = {
    "wolfe": {
        "email": "wolfecanyon@demo.gigsfill.com",
        "password": "WolfeCanyon2026!",
        "first_name": "Wolfe Canyon", "last_name": "Taphouse",
        "nights": FRI_SAT,
        "venue": {
            "venue_name": "Wolfe Canyon Taphouse",
            "description": ("Craft beer, pizza, pool tables and live music in "
                            "Westlake Village. Formerly 14 Cannons Brewery."),
            "address_line_1": "31125 Via Colinas, Ste 907",
            "city": "Westlake Village", "state": "CA", "postal_code": "91362",
            "latitude": 34.1497, "longitude": -118.8098,
            "timezone": "America/Los_Angeles",
            "venue_size": 120, "has_stage": 1,
            "stage_width_ft": 10, "stage_depth_ft": 8,
            "load_in_out_details": "Load in through the side door by the patio.",
            "arrival_time_type": "no_earlier_than",
            "arrival_no_earlier_than_hour": 5, "arrival_no_earlier_than_period": "PM",
            "default_pay_dollars": 300,
            "bar_tab_details": "2 drinks per performer.",
            "food_tab_details": "Pizza available on site.",
            "artist_frequency_days": 30, "payment_status": "active",
            "auto_flyers": 1, "require_same_day_approval": 1, "is_test": 1,
        },
    },
    # Enegren Brewing's taproom, Moorpark. Address and details confirmed before
    # showing it to them — a mockup with the wrong address sells nothing.
    "enegren": {
        "email": "thealley@demo.gigsfill.com",
        "password": "TheAlley2026!",
        "first_name": "The Alley", "last_name": "Enegren",
        "nights": FRI_SAT,
        "venue": {
            "venue_name": "The Alley at Enegren Brewing",
            "description": ("German-style lagers and live music in the Alley, "
                            "Enegren Brewing Company's outdoor taproom."),
            "address_line_1": "444 Zachary St",
            "city": "Moorpark", "state": "CA", "postal_code": "93021",
            "latitude": 34.2886, "longitude": -118.8814,
            "timezone": "America/Los_Angeles",
            "venue_size": 100, "has_stage": 1,
            "stage_width_ft": 12, "stage_depth_ft": 8,
            "load_in_out_details": "Load in through the roll-up door into the Alley.",
            "arrival_time_type": "no_earlier_than",
            "arrival_no_earlier_than_hour": 5, "arrival_no_earlier_than_period": "PM",
            "default_pay_dollars": 300,
            "bar_tab_details": "2 drinks per performer.",
            "food_tab_details": "Food truck most nights.",
            "artist_frequency_days": 30, "payment_status": "active",
            "auto_flyers": 1, "require_same_day_approval": 1, "is_test": 1,
        },
    },
}


def _upsert_user(db, spec):
    uid = db.execute(text("SELECT id FROM users WHERE email = :e"),
                     {"e": spec["email"]}).scalar()
    if uid:
        return uid, False
    db.execute(text(
        "INSERT INTO users (email, password, first_name, last_name, is_admin, "
        "email_verified, created_at) VALUES (:e, :p, :f, :l, 'false', 1, CURRENT_TIMESTAMP)"),
        {"e": spec["email"], "p": hash_password(spec["password"]),
         "f": spec["first_name"], "l": spec["last_name"]})
    return db.execute(text("SELECT id FROM users WHERE email = :e"),
                      {"e": spec["email"]}).scalar(), True


def _upsert_venue(db, uid, v):
    vid = db.execute(text("SELECT id FROM venues WHERE user_id = :u AND deleted_at IS NULL"),
                     {"u": uid}).scalar()
    if vid:
        return vid, False
    cols = ", ".join(["user_id"] + list(v) + ["created_at"])
    vals = ", ".join([":user_id"] + [f":{k}" for k in v] + ["CURRENT_TIMESTAMP"])
    db.execute(text(f"INSERT INTO venues ({cols}) VALUES ({vals})"), {"user_id": uid, **v})
    return db.execute(text("SELECT id FROM venues WHERE user_id = :u"), {"u": uid}).scalar(), True


def _clear_setup_gates(db, vid):
    """Satisfy the onboarding checklist and the payment-suspension guard."""
    for key in ("email_notifications", "contract_settings", "edit_profile"):
        if not db.execute(text("SELECT 1 FROM onboarding_visits WHERE entity_type='venue' "
                               "AND entity_id=:v AND task_key=:k"), {"v": vid, "k": key}).first():
            db.execute(text("INSERT INTO onboarding_visits (entity_type, entity_id, task_key, "
                            "visited_at) VALUES ('venue', :v, :k, CURRENT_TIMESTAMP)"),
                       {"v": vid, "k": key})
    if not db.execute(text("SELECT 1 FROM venue_tax_settings WHERE venue_id=:v"),
                      {"v": vid}).first():
        db.execute(text("INSERT INTO venue_tax_settings (venue_id, require_w9, updated_at) "
                        "VALUES (:v, 0, CURRENT_TIMESTAMP)"), {"v": vid})
    if not db.execute(text("SELECT 1 FROM entity_payment_settings WHERE entity_type='venue' "
                           "AND entity_id=:v"), {"v": vid}).first():
        db.execute(text(
            "INSERT INTO entity_payment_settings (entity_type, entity_id, stripe_customer_id, "
            "stripe_payment_method_id) VALUES ('venue', :v, :c, :p)"),
            {"v": vid, "c": f"cus_DEMO_{vid}_NOT_REAL", "p": f"pm_DEMO_{vid}_NOT_REAL"})
    db.execute(text("UPDATE venues SET payment_status='active', payment_suspended_at=NULL, "
                    "payment_suspension_reason=NULL WHERE id=:v"), {"v": vid})


def _post_nights(db, vid, nights, weeks, pay):
    """Post open nights, skipping any date already on the calendar."""
    have = {r[0] for r in db.execute(text("SELECT date FROM gigs WHERE venue_id=:v"),
                                     {"v": vid}).fetchall()}
    made = []
    d, end = date.today() + timedelta(days=1), date.today() + timedelta(weeks=weeks)
    while d <= end:
        if d.weekday() in nights and d.isoformat() not in have:
            db.execute(text(
                "INSERT INTO gigs (venue_id, date, start_time, end_time, pay, status, "
                "artist_type, band_formats, styles, created_at) "
                "VALUES (:v, :d, '20:00', '23:00', :p, 'open', 'Live Band', "
                "'Solo,Duo,Trio,Full Band', 'Rock,Country,Pop', CURRENT_TIMESTAMP)"),
                {"v": vid, "d": d.isoformat(), "p": pay})
            made.append(d)
        d += timedelta(days=1)
    return made


def _audit(db, vid):
    pub = db.execute(text(
        "SELECT COUNT(*) FROM gigs g JOIN venues v ON v.id = g.venue_id "
        "WHERE COALESCE(v.is_test,0) = 0 AND g.venue_id = :v AND g.status='open'"),
        {"v": vid}).scalar()
    blast = db.execute(text(
        "SELECT COUNT(*) FROM gigs g JOIN venues v ON v.id = g.venue_id "
        "AND COALESCE(v.is_test,0) = 0 WHERE g.status='open' AND g.date >= date('now') "
        "AND g.venue_id = :v"), {"v": vid}).scalar()
    slug = db.execute(text("SELECT slug FROM vanity_urls WHERE entity_type='venue' "
                           "AND entity_id=:v"), {"v": vid}).scalar()
    ok = (pub == 0 and blast == 0 and not slug)
    print(f"    in public gig search : {pub}")
    print(f"    selected for blasts  : {blast}")
    print(f"    vanity slug          : {slug or 'none'}")
    print(f"    -> {'PRIVATE AND SILENT' if ok else '** NOT PRIVATE — DO NOT SHARE **'}")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--venue", choices=sorted(VENUES), help="which demo to build")
    ap.add_argument("--weeks", type=int, default=6, help="how many weeks of nights to post")
    ap.add_argument("--list", action="store_true", help="show the existing demo venues")
    args = ap.parse_args()

    db = SessionLocal()
    if args.list or not args.venue:
        rows = db.execute(text(
            "SELECT v.id, v.venue_name, v.city, v.state, u.email, "
            "(SELECT COUNT(*) FROM gigs g WHERE g.venue_id = v.id AND g.status='open') AS open_gigs "
            "FROM venues v JOIN users u ON u.id = v.user_id "
            "WHERE COALESCE(v.is_test,0) = 1 AND v.deleted_at IS NULL ORDER BY v.id")).mappings().all()
        print(f"  {len(rows)} demo venue(s):")
        for r in rows:
            print(f"    #{r['id']:<4} {r['venue_name']:<30} {r['city']}, {r['state']:<4} "
                  f"{r['open_gigs']:>3} open   {r['email']}")
        db.close()
        return

    spec = VENUES[args.venue]
    uid, new_u = _upsert_user(db, spec)
    vid, new_v = _upsert_venue(db, uid, spec["venue"])
    _clear_setup_gates(db, vid)
    made = _post_nights(db, vid, spec["nights"], args.weeks, spec["venue"]["default_pay_dollars"])
    db.commit()

    print(f"  {spec['venue']['venue_name']}")
    print(f"    user  #{uid} {'(created)' if new_u else '(existing)'}  {spec['email']}")
    print(f"    venue #{vid} {'(created)' if new_v else '(existing)'}")
    print(f"    posted {len(made)} new open night(s)")
    print("    privacy audit:")
    ok = _audit(db, vid)
    print(f"\n    login: {spec['email']} / {spec['password']}")
    db.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
