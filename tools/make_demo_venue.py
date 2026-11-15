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

PLACEHOLDER BANDS. A calendar of nothing but open nights shows the product
but not the point; half-booked shows both. The calendar reads a booked gig's
name from a join on `artists` (routes/gigs.py:1491), so the bands have to be
real rows — which is why `artists.is_test` was added on 2026-10-14, mirroring
`venues.is_test`. Without it every invented band would turn up in the
directory real venues browse. The placeholders carry no `user_id`, so nothing
can email them, and `(Fake Artist)` is in the name so nobody is confused about
what they are looking at.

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
import random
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
    # Enegren Brewing's taproom, Moorpark. Address, suite, phone, website and
    # Instagram all checked against their own site and listings on 2026-10-14
    # — a mockup with the wrong address sells nothing. "The Alley" is their
    # outdoor space, shared with Hearth Woodfire, Lucas Sellers Winery and The
    # Craft House 805, which is why the venue is named for it rather than for
    # the brewery alone.
    "enegren": {
        "email": "enegren@demo.gigsfill.com",
        "password": "TheAlley2026!",
        "first_name": "The Alley", "last_name": "Enegren",
        "nights": FRI_SAT,
        "venue": {
            "venue_name": "The Alley at Enegren Brewing",
            "description": ("German-style craft lagers and live music in The Alley, "
                            "Enegren Brewing Company's outdoor taproom and biergarten. "
                            "Twelve taps, food from the neighbouring kitchens, and a "
                            "family-friendly yard built for a band."),
            "address_line_1": "444 Zachary St #120",
            "city": "Moorpark", "state": "CA", "postal_code": "93021",
            "latitude": 34.2886, "longitude": -118.8814,
            "website_url": "https://enegrenbrewing.com/",
            "website_public": 1,
            "instagram_url": "https://www.instagram.com/enegrenbrewing/",
            "timezone": "America/Los_Angeles",
            # These mirror what the user tuned on the Wolfe Canyon demo on
            # 2026-10-14, so the two mockups are configured the same way.
            # `has_stage = 0` is also the cautious reading: claiming a stage a
            # venue may not have is a claim about their room, and "no stage"
            # is the one a band can plan around either way.
            "venue_size": 100, "has_stage": 0,
            "stage_width_ft": 10, "stage_depth_ft": 8,
            "load_in_out_details": "Load in/out through the Alley gate.",
            "arrival_time_type": "no_earlier_than",
            "arrival_no_earlier_than_hour": 3, "arrival_no_earlier_than_period": "PM",
            "default_pay_dollars": 200,
            "bar_tab_details": "2 drinks per performer.",
            # True of The Alley: Enegren shares the yard with Hearth Woodfire,
            # Lucas Sellers Winery and The Craft House 805.
            "food_tab_details": "No food tab — food available from the kitchens in the Alley.",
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


def _add_preferred(db, vid, artist_ids):
    """Put the placeholder acts on the venue's My Artists list.

    A venue owner opening the demo should meet the thing the whole pitch is
    about -- "you already know who fills your room" -- not a tab reading (0).
    Approved outright: a demo has nobody to do the approving.
    """
    added = 0
    for aid in artist_ids:
        if db.execute(text("SELECT 1 FROM preferred_artists WHERE venue_id=:v "
                           "AND artist_id=:a"), {"v": vid, "a": aid}).first():
            continue
        db.execute(text(
            "INSERT INTO preferred_artists (venue_id, artist_id, status, created_at) "
            "VALUES (:v, :a, 'approved', CURRENT_TIMESTAMP)"), {"v": vid, "a": aid})
        added += 1
    return added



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


# Placeholder acts. Every name says "(Fake Artist)" so a venue owner reading
# the calendar over your shoulder is never misled about what they are seeing.
FAKE_BANDS = [
    "80s Cover Band (Fake Artist)",
    "90s Cover Band (Fake Artist)",
    "Taylor Swift (Fake Artist)",
    "Bon Jovi (Fake Artist)",
    "The Tribute Kings (Fake Artist)",
    "Acoustic Duo (Fake Artist)",
    "Classic Rock Revival (Fake Artist)",
    "Country Road Band (Fake Artist)",
]


def _ensure_fake_artists(db, city, state):
    """Create the placeholder acts once. `is_test = 1` keeps them out of the
    artist directory; no `user_id` means nothing can ever email them."""
    ids = []
    for name in FAKE_BANDS:
        aid = db.execute(text("SELECT id FROM artists WHERE name = :n"),
                         {"n": name}).scalar()
        if not aid:
            db.execute(text(
                "INSERT INTO artists (name, city, state, artist_type, band_formats, "
                "styles, is_test, created_at) VALUES (:n, :c, :s, 'Live Band', "
                "'Solo,Duo,Trio,Full Band', 'Rock,Country,Pop', 1, CURRENT_TIMESTAMP)"),
                {"n": name, "c": city, "s": state})
            aid = db.execute(text("SELECT id FROM artists WHERE name = :n"),
                             {"n": name}).scalar()
        ids.append(aid)
    return ids


def _post_nights(db, vid, nights, weeks, pay, until=None, booked_ratio=0.0,
                 start="20:00", end_time="23:00", city="", state=""):
    """Post nights, skipping any date already on the calendar.

    `booked_ratio` of them are marked booked against a placeholder act, so the
    calendar shows both states.

    Seeded-random, not alternating. Strict alternation was tried first and it
    lined up exactly with the Friday/Saturday pairing — every Friday booked,
    every Saturday open — which reads as "this venue never books Saturdays",
    and it used only half the band list. Seeding on the venue id keeps the
    result stable across re-runs so the demo does not reshuffle itself between
    showings.
    """
    have = {r[0] for r in db.execute(text("SELECT date FROM gigs WHERE venue_id=:v"),
                                     {"v": vid}).fetchall()}
    acts = _ensure_fake_artists(db, city, state) if booked_ratio > 0 else []
    rnd = random.Random(vid)

    # Collect the candidate dates first, then choose the booked ones per
    # MONTH. A flat random draw left the first month entirely open, and the
    # month the venue owner lands on is the only one some of them will look
    # at. Stratifying guarantees every month reads as half covered.
    cands = []
    d = date.today() + timedelta(days=1)
    last = until or (date.today() + timedelta(weeks=weeks))
    while d <= last:
        # Nobody books a band on Christmas Eve or Christmas Day; leaving them
        # on the calendar is the kind of detail a venue owner notices.
        if (d.month, d.day) not in ((12, 24), (12, 25)) \
                and d.weekday() in nights and d.isoformat() not in have:
            cands.append(d)
        d += timedelta(days=1)

    take_dates = set()
    if acts and booked_ratio > 0:
        by_month = {}
        for c in cands:
            by_month.setdefault((c.year, c.month), []).append(c)
        for _m, days in sorted(by_month.items()):
            k = max(1, round(len(days) * booked_ratio)) if days else 0
            for c in rnd.sample(days, min(k, len(days))):
                take_dates.add(c)

    made, booked, n = [], 0, 0
    for d in cands:
        if True:
            take = d in take_dates
            aid = rnd.choice(acts) if take else None
            # Built the way create_gig builds one, because a gig the app did
            # not create does not behave like one. The first version inserted
            # into `gigs` alone: no `gig_slots` row and `is_multi_slot = 0`,
            # so the Edit Gig dialog had no slot to read and showed neither
            # the timeslot nor the band. Every gig on this platform carries at
            # least one slot ("Always create slots" — routes/gigs.py:1223) and
            # `is_multi_slot` is hardcoded to 1 there, so match both.
            gid = db.execute(text(
                "INSERT INTO gigs (venue_id, date, start_time, end_time, pay, status, "
                "artist_id, artist_type, band_formats, styles, is_multi_slot, created_at) "
                "VALUES (:v, :d, :st, :et, :p, :status, :aid, 'Live Band', "
                "'Solo,Duo,Trio,Full Band', 'Rock,Country,Pop', 1, CURRENT_TIMESTAMP) "
                "RETURNING id"),
                {"v": vid, "d": d.isoformat(), "st": start, "et": end_time, "p": pay,
                 "status": "booked" if take else "open", "aid": aid}).scalar()
            db.execute(text(
                "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
                "status, artist_id, artist_type, band_formats, styles, deal_type, "
                "door_pct, guarantee_cents, apply_override, created_at) "
                "VALUES (:g, 1, :st, :et, :p, :status, :aid, 'Live Band', "
                "'Solo,Duo,Trio,Full Band', 'Rock,Country,Pop', 'flat', 0, 0, 0, "
                "CURRENT_TIMESTAMP)"),
                {"g": gid, "st": start, "et": end_time, "p": pay,
                 "status": "booked" if take else "open", "aid": aid})
            made.append(d)
            booked += 1 if take else 0
            n += 1
    return made, booked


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
    ap.add_argument("--until", help="post through this date instead (YYYY-MM-DD)")
    ap.add_argument("--booked", type=float, default=0.0,
                    help="> 0 books every other night against a placeholder act")
    ap.add_argument("--start", default="20:00", help="gig start time (HH:MM)")
    ap.add_argument("--end", default="23:00", help="gig end time (HH:MM)")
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

    # Never re-fake a venue that has been handed over. Once
    # `tools/promote_demo_venue.py` has turned one of these into a real
    # venue (`is_test = 0`), this script is idempotent in the wrong
    # direction: it would post invented nights onto a live calendar, book
    # placeholder acts against a real business, put them back on My
    # Artists and re-insert the fake Stripe ids -- and with `is_test` off,
    # the open nights would go straight into public gig search and into
    # the open-gig digest to real artists. Refuse, loudly. 2026-11-15.
    if not new_v:
        is_demo = db.execute(text("SELECT COALESCE(is_test, 0) FROM venues "
                                  "WHERE id = :v"), {"v": vid}).scalar()
        if not is_demo:
            print(f"  REFUSING: venue #{vid} ({spec['venue']['venue_name']}) is a "
                  f"REAL venue now (is_test = 0).")
            print("  This tool fabricates gigs, bookings and payment ids. Running "
                  "it here would")
            print("  publish invented nights to real artists. Nothing was changed.")
            db.rollback()
            db.close()
            sys.exit(3)

    _clear_setup_gates(db, vid)
    until = None
    if args.until:
        until = date.fromisoformat(args.until)
    made, booked = _post_nights(
        db, vid, spec["nights"], args.weeks, spec["venue"]["default_pay_dollars"],
        until=until, booked_ratio=args.booked, start=args.start, end_time=args.end,
        city=spec["venue"]["city"], state=spec["venue"]["state"])
    acts = _ensure_fake_artists(db, spec["venue"]["city"], spec["venue"]["state"])
    # The platform owner's own bands go on the list too, so they are eligible
    # to book a demo night and it reaches them in the digest -- which is how
    # the mockups get exercised end to end. Resolved from `is_admin` rather
    # than hardcoded, so it follows whoever owns the platform.
    acts += [r[0] for r in db.execute(text(
        "SELECT a.id FROM artists a JOIN users u ON u.id = a.user_id "
        "WHERE a.deleted_at IS NULL AND LOWER(u.is_admin) IN ('true','1')")).fetchall()]
    pref = _add_preferred(db, vid, acts)
    db.commit()

    print(f"  {spec['venue']['venue_name']}")
    print(f"    user  #{uid} {'(created)' if new_u else '(existing)'}  {spec['email']}")
    print(f"    venue #{vid} {'(created)' if new_v else '(existing)'}")
    print(f"    posted {len(made)} new night(s) — {booked} booked, {len(made)-booked} open")
    print(f"    added {pref} act(s) to My Artists")
    print("    privacy audit:")
    ok = _audit(db, vid)
    print(f"\n    login: {spec['email']} / {spec['password']}")
    db.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
