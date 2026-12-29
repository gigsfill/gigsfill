#!/usr/bin/env python3
"""A throwaway GigsFill, seeded for filming.

Production is never recorded. It holds real artists' names and email
addresses and none of them agreed to appear in a marketing video; it
also cannot be driven as a venue, and its calendar looks like whatever
happened to be true that week rather than what the story needs.

So: a scratch SQLite file, the real `setup_database()`, the real signup
endpoint, and a venue whose month was dealt on purpose.

    from video import demo_env
    with demo_env.running() as demo:
        demo.base_url            # http://127.0.0.1:8099
        demo.venue["email"]      # the account to film as

Mail cannot leave: the instance's SMTP host is pointed at a closed port
on localhost, so a send fails in milliseconds and goes nowhere.
"""
import contextlib
import json
import os
import pathlib
import random
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
# The app's own interpreter, not whichever one is running this file: the
# recording side runs under the Playwright venv, which has no SQLAlchemy,
# and the server side needs the app's dependencies.
APP_PYTHON = str(ROOT / "venv" / "bin" / "python")
PORT = 8099
PASSWORD = "FilmDay!2026"

# example.com, reserved by RFC 2606 for exactly this: valid to every
# address parser and deliverable to nobody. A `.test` address passes
# signup's own regex and is then refused by the login endpoint's stricter
# validator, which is a confusing half hour to spend.
VENUE = {
    "role": "venue", "first_name": "Dana", "last_name": "Reyes",
    "email": "venue@example.com", "password": PASSWORD,
    "phone": "8055550142",
    "venue_name": "The Lantern Room", "address": "411 Oak Street",
    "city": "Thousand Oaks", "state": "CA", "zip": "91360",
    "description": "Neighbourhood bar with a corner stage and a loud Friday.",
    "default_pay_dollars": 300, "default_pay_cents": 0, "default_pay": 300.0,
    # DAYS, not a word. The real signup field is
    # `<input type="number" min="0" max="365">`, so a venue cannot
    # submit "Weekly" -- but the server stores whatever it is sent
    # (`data.get("performance_frequency", 30)`, no coercion), and
    # `venues.artist_frequency_days` is INTEGER in name only under
    # SQLite's dynamic typing. The string sat there happily until
    # `gig_modal.py` did `int(freq_days)` and 500'd the gig modal
    # for every artist in the demo. Production holds 28/30/60/90
    # and nothing else, so this was the seed and not the app.
    # ZERO, meaning no limit: at 30 the demo act's own January
    # bookings are 7 days apart, so every gig modal opened on a
    # red "Frequency Limitation" warning with Book disabled --
    # under narration that says you book it yourself. 0 is a
    # real setting (the field is min=0) and is the one that
    # shows the feature rather than its guard rail.
    "performance_frequency": 0, "capacity": 120,
    "has_stage": 1, "stage_width_ft": 16, "stage_depth_ft": 10,
    "has_sound_equipment": 1,
    "sound_equipment_description": "PA, two monitors, vocal mics.",
    "has_sound_engineer": 0, "has_lighting": 1,
    "lighting_description": "Simple front wash.",
    "bar_tab_details": "$40 tab for the band.",
    "pro_certified": 1, "arrival_time_type": "flexible",
}

ARTIST = {
    "role": "artist", "first_name": "Mick", "last_name": "Alvarez",
    "email": "artist@example.com", "password": PASSWORD,
    "phone": "8055550177",
    "artist_name": "The Harbor Lights", "artist_type": "Live Band",
    "city": "Thousand Oaks", "state": "CA",
    "styles": "Rock,Blues", "band_formats": "Trio,Full Band",
}

# Other acts, so an artist-side video has a market to look at and a
# venue-side one has somebody to be booked by. Invented, every one.
# A Live Band must declare a lineup and at least one style at signup, the
# same as a real one does.
EXTRA_ARTISTS = [
    ("Nora Vance", "Nora Vance", "DJ", "Thousand Oaks", "CA", "", ""),
    ("Sam Okafor", "The Wild Mile", "Live Band", "Westlake Village", "CA",
     "Full Band", "Rock,Americana"),
    ("Jess Lindqvist", "Jess & the Lowtide", "Live Band", "Camarillo", "CA",
     "Trio", "Indie,Folk"),
    ("Ray Castellanos", "Trivia With Ray", "Trivia Host", "Thousand Oaks", "CA",
     "", ""),
]


def _post(base, path, payload, cookie=None):
    req = urllib.request.Request(
        base + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 **({"Cookie": cookie} if cookie else {})},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b"").decode()[:400], e.headers


def _free(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _settings(db_path, pairs):
    con = sqlite3.connect(db_path)
    for k, v in pairs.items():
        con.execute("DELETE FROM platform_settings WHERE setting_key = ?", (k,))
        con.execute("INSERT INTO platform_settings (setting_key, setting_value) "
                    "VALUES (?, ?)", (k, str(v)))
    con.commit()
    con.close()


def build_db(db_path: pathlib.Path):
    """Schema + the settings a filmed instance needs."""
    env = dict(os.environ, GIGSFILL_DB_PATH=str(db_path))
    subprocess.run(
        [APP_PYTHON, "-c",
         "import backend.db as d; d.setup_database(); print('schema ok')"],
        cwd=ROOT, env=env, check=True, capture_output=True)
    _settings(str(db_path), {
        # Nothing may leave the box. A closed port fails instantly.
        "platform_smtp_server": "127.0.0.1",
        "platform_smtp_port": 1,
        "platform_email": "booking@example.com",
        "platform_email_password": "",
        # The live fee schedule, so any price on screen is the real price.
        "platform_fee_tiers": "1000:10,2500:7.5,0:5",
        "platform_min_fee": 5,
        "platform_max_fee": 0,
        "platform_fee_venue_percent": 100,
        "platform_fee_artist_percent": 0,
        "signups_enabled": "true",
        # Seeding makes seven accounts in a row and the live limits are
        # 3 signups and 5 logins a minute. These are runtime settings by
        # design (see backend/rate_limiter.py), so raising them for the
        # scratch instance needs no code change and touches nothing else.
        "rate_signup": 500,
        "rate_login": 500,
    })


def start(db_path: pathlib.Path, port=PORT):
    env = dict(os.environ, GIGSFILL_DB_PATH=str(db_path),
               GIGSFILL_ENV="dev", DATABASE_URL="",
               # Never the scheduler: this instance exists for 90 seconds
               # and must not try to send anything to anyone.
               GIGSFILL_RUN_SCHEDULERS="",
               # Its own rate-limit counters. The live limiter is backed by
               # Redis on this box, and a demo instance hammering signup
               # through the same store would count against real visitors.
               RATELIMIT_STORAGE_URI="memory://")
    # The server's own log goes to a FILE, not a pipe that nothing
    # drains. Four separate probes tried to reconstruct a 500 from the
    # outside -- each one failed on its own session or its own port and
    # reported a status that had nothing to do with the app -- when the
    # traceback was being written all along and thrown away.
    log_path = db_path.parent / "server.log"
    log = open(log_path, "wb")
    proc = subprocess.Popen(
        [APP_PYTHON, "-m", "uvicorn", "backend.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    proc._gf_log = log_path
    base = f"http://127.0.0.1:{port}"
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("demo server died:\n" +
                               pathlib.Path(proc._gf_log).read_text(errors="replace")[-2000:])
        try:
            with urllib.request.urlopen(base + "/health", timeout=2) as r:
                if r.status == 200:
                    return proc, base
        except Exception:
            time.sleep(0.5)
    proc.kill()
    raise RuntimeError("demo server never answered /health")


def seed(base, db_path):
    """Create the accounts through the real signup endpoint, then do the
    one thing a filmed account needs that a new account does not have:
    a verified email address."""
    made = {}
    for key, payload in (("venue", VENUE), ("artist", ARTIST)):
        code, body, _ = _post(base, "/api/signup", payload)
        if code not in (200, 201):
            raise RuntimeError(f"{key} signup failed: {code} {body}")
        made[key] = dict(payload)

    for first, name, atype, city, st, formats, styles in EXTRA_ARTISTS:
        code, body, _ = _post(base, "/api/signup", {
            "role": "artist", "first_name": first.split()[0],
            "last_name": first.split()[-1],
            "email": f"{name.lower().replace(' ', '')}@example.com",
            "password": PASSWORD, "phone": "805555%04d" % random.randint(0, 9999),
            "artist_name": name, "artist_type": atype,
            "city": city, "state": st,
            "band_formats": formats, "styles": styles,
        })
        if code not in (200, 201):
            # Loudly: a missing act means an empty market in an artist-side
            # video, and the first version of this failed four out of four
            # in silence.
            raise RuntimeError(f"{name} signup failed: {code} {body}")

    con = sqlite3.connect(str(db_path))
    con.execute("UPDATE users SET email_verified = 1")
    con.commit()
    con.close()
    return made


def deal_month(db_path, venue_email=VENUE["email"]):
    """Give the venue a month worth filming.

    Dealt from TODAY, not from the 1st: a calendar whose bookings are all
    in the past renders them dimmed, and the story of every venue video
    is a night that has not happened yet. Two past nights stay, so the
    room looks like one that has been running rather than one that opened
    this morning.

    Written straight to the scratch database -- these are the stage set,
    not a flow under test.
    """
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    vid = con.execute(
        "SELECT v.id FROM venues v JOIN users u ON u.id = v.user_id "
        "WHERE u.email = ?", (venue_email,)).fetchone()["id"]
    artists = {r["name"]: (r["id"], r["artist_type"]) for r in
               con.execute("SELECT id, name, artist_type FROM artists").fetchall()}

    today = date.today()

    def next_weekday(after_days, weekday):
        """The first `weekday` (0=Mon) at least `after_days` from today."""
        d = today + timedelta(days=after_days)
        return d + timedelta(days=(weekday - d.weekday()) % 7)

    # Fridays are the spine of the month. The SECOND one from here is left
    # empty on purpose: it is the night the Post a Gig video fills.
    fri1, fri2 = next_weekday(1, 4), next_weekday(8, 4)
    plan = [
        # The DEMO ACT's own past night. The other two belong to other
        # bands, so without this the artist's Payments tab is a page of
        # zeroes -- "No earnings history yet" under narration about
        # getting paid. `seed_paid_history` settles whatever is in the
        # past, so one booked night here is the whole fix.
        (today - timedelta(days=16), "20:00", "23:00", 400, "The Harbor Lights"),
        (today - timedelta(days=9),  "19:00", "22:00", 300, "The Wild Mile"),
        (today - timedelta(days=2),  "20:00", "23:00", 350, "Nora Vance"),
        (fri1,                       "19:00", "22:00", 300, "The Harbor Lights"),
        (fri1 + timedelta(days=1),   "20:00", "23:00", 350, "Jess & the Lowtide"),
        (next_weekday(5, 3),         "18:00", "20:00", 200, "Trivia With Ray"),
        (fri2 + timedelta(days=1),   "20:00", "23:00", 350, None),
        (next_weekday(12, 3),        "18:00", "20:00", 200, None),
        (fri2 + timedelta(days=8),   "19:00", "22:00", 300, "The Harbor Lights"),
    ]
    for d, start, end, pay, who in plan:
        aid, atype = artists.get(who, (None, "Live Band"))
        cur = con.execute(
            "INSERT INTO gigs (venue_id, artist_id, date, start_time, end_time, "
            " pay, status, artist_type, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (vid, aid, d.isoformat(), start, end, float(pay),
             "booked" if aid else "open", atype))
        # One slot per night, which is what posting a gig really creates.
        # Without it the gig has NO `gig_slots` rows, the Gig Line-Up board
        # reads "0 open slots", and every act on it is labelled "No
        # Matching Slot" -- true of a slotless gig, and the wrong picture
        # under narration about picking somebody (2026-12-28). A legacy
        # single-slot gig with no slot rows is a real shape, but it is not
        # the shape a venue posting a night today ends up with.
        con.execute(
            "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, "
            " pay, artist_id, status, artist_type, band_formats, styles) "
            "VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cur.lastrowid, start, end, float(pay), aid,
             "booked" if aid else "open", atype,
             "Trio,Full Band" if atype == "Live Band" else "",
             "Rock,Americana,Indie,Blues,Folk" if atype == "Live Band" else ""))
    con.commit()
    con.close()
    return {"empty_friday": fri2.isoformat()}


def mark_set_up(db_path):
    """Make the demo accounts look like accounts that have been used.

    A brand-new venue is met by the Setup Checklist, which blocks the
    page until a card and tax settings exist -- correct for a real
    signup, and not what any of these videos is about. These rows say
    "this venue is configured" to `_check_venue_mandatory` and the
    checklist's visit log. Nothing here talks to Stripe or stands for
    anything real: it is a scratch database that exists for one take.
    """
    con = sqlite3.connect(str(db_path))
    vid = con.execute("SELECT id FROM venues LIMIT 1").fetchone()[0]
    aid = con.execute("SELECT id FROM artists WHERE name = ? LIMIT 1",
                      (ARTIST["artist_name"],)).fetchone()[0]

    con.execute("INSERT OR REPLACE INTO entity_payment_settings "
                "(entity_type, entity_id, stripe_customer_id) "
                "VALUES ('venue', ?, 'cus_demo_filming')", (vid,))
    # No fake stripe_payment_method_id: the Payments tab asks Stripe about
    # whatever id it finds, and this instance has no Stripe key, so an
    # invented one turns into a 500 on screen. The venue is unsuspended by
    # `is_test`, not by pretending a card exists.
    # `is_test` is the product's own answer to this: a demo venue is never
    # auto-suspended for having no card, because (the comment in
    # stripe_connect.py) "these exist to be shown to a real business, and a
    # mockup that opens on Venue Suspended is worse than no mockup". It
    # also keeps the venue out of search and out of artist-facing mail,
    # which is what a filmed account should be.
    con.execute("UPDATE venues SET is_test = 1 WHERE id = ?", (vid,))
    con.execute("INSERT OR REPLACE INTO entity_payment_settings "
                "(entity_type, entity_id, stripe_connect_account_id, "
                " stripe_connect_onboarding_complete) "
                "VALUES ('artist', ?, 'acct_demo_filming', 1)", (aid,))
    con.execute("INSERT OR REPLACE INTO venue_tax_settings (venue_id, require_w9) "
                "VALUES (?, 0)", (vid,))
    # The TIN columns are NOT NULL, so they get obvious non-values: this
    # row exists to satisfy a checklist, and a demo database should not
    # contain anything shaped like a real taxpayer number.
    con.execute("INSERT OR IGNORE INTO w9_forms (entity_type, entity_id, tax_name, "
                " tax_classification, address_line_1, city, state, zip_code, "
                " tin_type, tin_encrypted, tin_last4, certified_at, tax_year) "
                "VALUES ('artist', ?, ?, 'individual', '12 Harbor Way', "
                " 'Thousand Oaks', 'CA', '91360', 'ssn', 'demo', '0000', "
                " CURRENT_TIMESTAMP, ?)",
                (aid, ARTIST["artist_name"], date.today().year))
    # Every checklist task, READ FROM THE PRODUCT rather than listed here.
    #
    # This was a hand-written tuple of three keys, and on 2026-12-23
    # `pro_licensing` was added to `VENUE_TASKS` -- so from that day the
    # demo venue opened on the Setup Checklist modal, which sits over the
    # calendar and fails any take on the first `wait_for_selector`. The
    # README already warns that a venue without these rows "opens on the
    # Setup Checklist, which is a different video"; what it could not warn
    # about is the list growing underneath. Deriving it means the next
    # task added costs nothing here.
    #
    # `payments` and `tax_settings` are additionally gated on real rows by
    # `_check_venue_mandatory`, and this function seeds those (a card, a
    # W-9) a few lines above -- the visit row alone would not satisfy them.
    try:
        from backend.routes.onboarding import VENUE_TASKS, ARTIST_TASKS
        venue_keys = tuple(t["key"] for t in VENUE_TASKS)
        artist_keys = tuple(t["key"] for t in ARTIST_TASKS)
    except Exception:
        # Importable in the recording venv; if that ever stops being true,
        # fall back to the known list rather than leaving the checklist up.
        venue_keys = ("email_notifications", "payments", "contract_settings",
                      "tax_settings", "pro_licensing", "edit_profile")
        artist_keys = ("edit_profile",)
    for etype, eid, keys in (("venue", vid, venue_keys),
                             ("artist", aid, artist_keys)):
        for k in keys:
            con.execute("INSERT OR IGNORE INTO onboarding_visits "
                        "(entity_type, entity_id, task_key) VALUES (?, ?, ?)",
                        (etype, eid, k))
    # Live, so the room is not wearing "Your venue is hidden -- no artist
    # can see it yet" across the top of every frame. That banner is
    # correct and useful for a real venue mid-setup, and it is the wrong
    # sentence to put in a marketing video about a working calendar.
    # `is_live` is the product's own switch (Settings -> Venue Visibility),
    # not a flag invented for filming.
    con.execute("UPDATE venues SET is_live = 1 WHERE id = ?", (vid,))

    # Three acts the room already knows. The Hold Gig panel offers a gig
    # to these first, in order, and with an empty list it has nothing to
    # show -- "My Artists (0)" is a true thing about a brand-new venue
    # and the wrong thing to film.
    for name in ("The Harbor Lights", "Nora Vance", "The Wild Mile"):
        row = con.execute("SELECT id FROM artists WHERE name = ?", (name,)).fetchone()
        if row:
            con.execute("INSERT OR IGNORE INTO preferred_artists "
                        "(venue_id, artist_id, status) VALUES (?, ?, 'approved')",
                        (vid, row[0]))

    con.commit()
    con.close()


def seed_availability(db_path, venue_email=VENUE["email"]):
    """Acts that have marked themselves free for the open nights.

    A `venue_books` room's whole screen is "who can play this date", and
    with no rows the Gig Line-Up board is honest and empty -- which is a
    true thing about a venue that switched the setting on five minutes
    ago, and the wrong thing to film. Same reasoning as the preferred
    list in `mark_set_up`.

    An availability declaration is one row: `gig_waitlist` with
    `source='availability'` (`booking_mode.SOURCE_AVAILABILITY`), which
    is exactly what `declare_availability` writes. Nothing here invents a
    state the product cannot reach -- these are the rows an artist
    pressing "I'm Available" would leave.

    Returns the gig ids that now have somebody on them, soonest first, so
    the flow can open one by name instead of guessing at the board.
    """
    con = sqlite3.connect(str(db_path))
    vid = con.execute("SELECT v.id FROM venues v JOIN users u ON u.id = v.user_id "
                      "WHERE u.email = ?", (venue_email,)).fetchone()[0]
    def artist_id(name):
        row = con.execute("SELECT id FROM artists WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    # The open nights the month was dealt with, soonest first. Taking them
    # from the table rather than recomputing the dates keeps this in step
    # with `deal_month` if the plan there ever changes.
    open_gigs = [r[0] for r in con.execute(
        "SELECT id FROM gigs WHERE venue_id = ? AND status = 'open' "
        "  AND artist_id IS NULL ORDER BY date", (vid,)).fetchall()]

    # Three acts on the first open night and two on the second: enough to
    # look like a choice, few enough to read at a glance. The first night
    # is the one the flow opens, so it gets the fuller list.
    casting = [
        ("The Harbor Lights", "Jess & the Lowtide", "The Wild Mile"),
        ("Nora Vance", "The Wild Mile"),
    ]
    filled = []
    for gid, names in zip(open_gigs, casting):
        for name in names:
            aid = artist_id(name)
            if aid is None:
                continue
            con.execute("INSERT OR IGNORE INTO gig_waitlist "
                        "(gig_id, artist_id, source) VALUES (?, ?, 'availability')",
                        (gid, aid))
        filled.append(gid)
    con.commit()
    con.close()
    return filled


# The band, for the Availability video. Invented, every one -- and the
# surnames are deliberately varied, because `band-calendar.js` draws each
# member as INITIALS (first letter of first and last name) and three
# people whose initials collide render as one square repeated.
BANDMATES = [
    ("Rosa", "Delacroix", "rosa.d@example.com"),
    ("Theo", "Nakamura", "theo.n@example.com"),
    ("Gil", "Baptiste", "gil.b@example.com"),
]


def seed_band_days_off(db_path, artist_name=ARTIST["artist_name"]):
    """A band whose members have marked days, for the Availability tab.

    The tab is one thing -- `#bandCalendar` in `mode="band"` -- and with a
    one-person act it is an empty grid, which is a true thing about a solo
    artist and the wrong thing to film under narration about seeing when
    everyone is free.

    These are the rows the product itself writes. A member clicking a day
    on this grid gets `member_days_off(user_id, artist_id, day)` with the
    band's id; the same person marking themselves off on their own profile
    gets `artist_id = 0`, which covers every band they play in. Both
    shapes are seeded, because line 6 of the script is about exactly that
    difference and the grid labels them apart (`scope` is "band" or
    "all").

    Days are relative to TODAY and are chosen so the month on screen has
    gaps in it: a grid where everybody is away every day says nothing
    about seeing when the band is free. One day carries all three, which
    is the `everyone_off` case the closing lines are about -- and which
    still refuses nothing.
    """
    con = sqlite3.connect(str(db_path))
    row = con.execute("SELECT id, user_id FROM artists WHERE name = ?",
                      (artist_name,)).fetchone()
    if not row:
        con.close()
        return 0
    aid, owner_id = row

    ids = []
    for first, last, email in BANDMATES:
        got = con.execute("SELECT id FROM users WHERE email = ?",
                          (email,)).fetchone()
        if got:
            ids.append(got[0])
            continue
        con.execute(
            "INSERT INTO users (email, password, first_name, last_name, "
            " phone, email_verified, created_at) "
            "VALUES (?,?,?,?,?,1,datetime('now'))",
            (email, "x-not-a-login", first, last, "8055550000"))
        ids.append(con.execute("SELECT last_insert_rowid()").fetchone()[0])
        # On the act, so `_member_ids_for_artist` returns them. Without
        # this the calendar endpoint answers `{"days": {}, "members": []}`
        # and the grid is empty however many days-off rows exist.
        con.execute(
            "INSERT OR IGNORE INTO entity_users (entity_type, entity_id, "
            " user_id, role, created_at) "
            "VALUES ('artist', ?, ?, 'member', datetime('now'))",
            (aid, ids[-1]))

    today = date.today()
    # (member index or None for the account's own user, days from today,
    #  band-scoped or global)
    marks = [
        (0, 4, True), (0, 5, True), (0, 18, True),
        (1, 9, True), (1, 10, True), (1, 11, False),   # Theo is away a week
        (2, 12, True), (2, 26, True),
        (None, 19, True),                              # the viewer's own
        # The one night nobody can make. It still books -- the dialog
        # warns and names all four, and nothing refuses.
        (0, 23, True), (1, 23, True), (2, 23, True), (None, 23, True),
    ]
    for who, offset, band_scoped in marks:
        uid = owner_id if who is None else ids[who]
        con.execute(
            "INSERT OR IGNORE INTO member_days_off (user_id, artist_id, day, "
            " created_at) VALUES (?,?,?,datetime('now'))",
            (uid, aid if band_scoped else 0,
             (today + timedelta(days=offset)).isoformat()))
    # ── a marked day that is ALSO an open night ────────────────────────
    #
    # Line 7 is "the booking still goes through -- we warn you and name
    # who's out", and that warning only exists on a gig modal. A day
    # chosen by arithmetic lands on a night with no gig on it perhaps
    # four times in five, so the date is taken from the gigs table
    # instead: two members off on the soonest open night, which is a
    # warning and not the `everyone_off` one, because the stronger
    # sentence belongs to the day nobody can make.
    warn_day = None
    row = con.execute(
        "SELECT date FROM gigs WHERE status = 'open' AND artist_id IS NULL "
        "  AND date(date) > date('now') ORDER BY date LIMIT 1").fetchone()
    if row:
        warn_day = str(row[0])[:10]
        for uid in ids[:2]:
            con.execute(
                "INSERT OR IGNORE INTO member_days_off (user_id, artist_id, "
                " day, created_at) VALUES (?,?,?,datetime('now'))",
                (uid, aid, warn_day))

    con.commit()
    n = con.execute("SELECT COUNT(*) FROM member_days_off").fetchone()[0]
    con.close()
    return {"rows": n, "warn_day": warn_day,
            "marked": [(today + timedelta(days=o)).isoformat()
                       for _, o, _ in marks]}


def seed_roster(db_path, venue_email=VENUE["email"]):
    """A roster with every state on it, for the Artist Roster video.

    `mark_set_up` leaves three acts, all `approved`, which is the right
    stage set for the Hold Gig panel and the wrong one here: four of the
    video's ten lines are about the OTHER states, and a list where every
    row says the same thing has nothing to point at.

    `preferred_artists.status` carries four live values and the video
    names three of them -- `pending` (they asked), `invited`
    (`make_artist_preferred` wrote it and the act has not answered) and
    `denied`, which `my-artists.js` renders in its merged
    "Preferred Status Revoked/Banned" filter alongside `venue_artist_bans`.
    A ban is a SEPARATE table, not a status, so the row keeps whatever
    status it had and the ban is what hides the venue's gigs.

    The overrides are real columns on the same row, and the pay one is
    applied as a MAX against the gig's own figure -- it can only raise an
    act's pay, which is what line 7 says.
    """
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    vid = con.execute("SELECT v.id FROM venues v JOIN users u ON u.id = v.user_id "
                      "WHERE u.email = ?", (venue_email,)).fetchone()[0]

    def aid(name):
        r = con.execute("SELECT id FROM artists WHERE name = ?", (name,)).fetchone()
        return r["id"] if r else None

    # (act, status) -- the three already seeded stay approved.
    states = [("Jess & the Lowtide", "pending"),
              ("Trivia With Ray", "invited")]
    for name, status in states:
        a = aid(name)
        if not a:
            continue
        con.execute("INSERT OR IGNORE INTO preferred_artists (venue_id, "
                    " artist_id, status) VALUES (?,?,?)", (vid, a, status))
        con.execute("UPDATE preferred_artists SET status = ? "
                    "WHERE venue_id = ? AND artist_id = ?", (status, vid, a))

    # The overrides line 7 points at: a higher guarantee than the room's
    # default $300, and a shorter gap than its own frequency rule.
    a = aid(ARTIST["artist_name"])
    if a:
        con.execute("UPDATE preferred_artists SET pay_dollars_override = 450, "
                    " pay_cents_override = 0, frequency_days_override = 14 "
                    "WHERE venue_id = ? AND artist_id = ?", (vid, a))

        # The record. Two typed notes with dates, because `note_date` is
        # the day the note is ABOUT and `created_at` is when it was typed
        # -- Saturday's show written up on Monday files under Saturday --
        # and the panel is a dated LOG, so one note reads as an empty one.
        # The automatic lines are DERIVED from the bookings already seeded
        # (`services/venue_artist_log.timeline`) and are not written here;
        # writing them would be a second copy that can contradict its
        # source, which is the one failure deriving them rules out.
        owner = con.execute("SELECT user_id FROM venues WHERE id = ?",
                            (vid,)).fetchone()["user_id"]
        for days, body in ((34, "Packed the room on a Thursday. Brought "
                                "their own crowd and the bar did well."),
                           (12, "Asked about a Friday in the spring - "
                                "worth holding one for them.")):
            con.execute(
                "INSERT INTO venue_artist_notes (venue_id, artist_id, "
                " note_date, body, author_user_id, created_at) "
                "VALUES (?,?,?,?,?,datetime('now'))",
                (vid, a, (date.today() - timedelta(days=days)).isoformat(),
                 body, owner))

        # A night this act called off, so line 8's *"every night they
        # cancelled"* has something on screen to point at. The first take
        # filmed a record of bookings only -- true, and the narration
        # claiming more than the picture shows is the mismatch the owner
        # has caught three times now.
        #
        # `cancelled_by` is the whole point of the row. The table records
        # BOTH directions -- the venue-cancels branch writes one too, so
        # the re-blast does not reach the act just taken off the night --
        # so an unattributed row prints the neutral sentence rather than
        # an accusation. This one is deliberately `artist`, because that
        # is what the line is about; a venue-cancelled night would render
        # as the venue's own doing and say nothing about the act.
        _past = (date.today() - timedelta(days=21)).isoformat()
        con.execute(
            "INSERT INTO gigs (venue_id, title, date, start_time, end_time, "
            " pay, status, artist_type, created_at) "
            "VALUES (?,?,?,?,?,?,'open','Live Band',datetime('now'))",
            (vid, "Saturday Night Live Music", _past, "20:00", "23:00", 300.0))
        _gid = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.execute(
            "INSERT OR IGNORE INTO gig_cancelled_artists (gig_id, artist_id, "
            " cancelled_by, cancelled_at) VALUES (?,?,'artist',?)",
            (_gid, a, (date.today() - timedelta(days=24)).isoformat() + " 11:00:00"))

    con.commit()
    n = con.execute("SELECT COUNT(*) FROM preferred_artists WHERE venue_id = ?",
                    (vid,)).fetchone()[0]
    con.close()
    return n


def seed_showcase(db_path, artist_name=ARTIST["artist_name"]):
    """A showcase with fans who answered and venues who were pitched.

    The Showcases panel is a list, and with nothing in it the page is one
    static sentence -- "No showcases yet" -- for the whole take, under
    narration about creating one, collecting replies and hearing back
    from a room. So the stage set is a showcase mid-flight: RSVPs from
    the act's own list (which is what lets the pitch quote a number),
    pitches out to three rooms, and one of them already a YES with terms.

    The YES is deliberately an UNCLAIMED pitch -- `claimed_venue_id` NULL
    with `reply = 'yes'` -- because that is the case the product is for
    and the one its own cancellation notice had to be fixed to cover: a
    cold room answers through `reply_token` without ever making an
    account.
    """
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT id FROM artists WHERE name = ?",
                      (artist_name,)).fetchone()
    if not row:
        con.close()
        return 0
    aid = row["id"]
    target = (date.today() + timedelta(days=38)).isoformat()
    con.execute(
        "INSERT INTO artist_showcases (artist_id, slug, title, pitch, city, "
        " state, target_date, window_text, target_headcount, status, "
        " rsvp_deadline, start_time, end_time, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,'open',?,?,?,datetime('now'))",
        (aid, "harbor-lights-spring", "The Harbor Lights - Spring Showcase",
         "A full-band night of originals and covers. We bring our own "
         "crowd: everyone below has already said they are coming.",
         "Thousand Oaks", "CA", target, "Any Friday or Saturday", 60,
         (date.today() + timedelta(days=24)).isoformat(), "20:00", "23:00"))
    sid = con.execute("SELECT last_insert_rowid()").fetchone()[0]

    fans = [("Dana Whitfield", "dana.w@example.com", "yes", 4),
            ("Marco Reyes", "marco.reyes@example.com", "yes", 2),
            ("Priya Nandakumar", "priya.n@example.com", "yes", 6),
            ("Tom Beckett", "t.beckett@example.com", "yes", 2),
            ("Sarah Lindqvist", "s.lind@example.com", "maybe", 2),
            ("Will Okafor", "will.okafor@example.com", "yes", 3)]
    for name, email, answer, party in fans:
        con.execute(
            "INSERT INTO showcase_rsvps (showcase_id, name, email, answer, "
            " party_size, created_at, source) "
            "VALUES (?,?,?,?,?,datetime('now'),'email')",
            (sid, name, email, answer, party))

    rooms = [("The Parlour Room", "booking@parlourroom.example", "Ray", "yes"),
             ("Ironwood Tavern", "events@ironwood.example", "Alma", None),
             ("The Blue Mallard", "hello@bluemallard.example", "Jo", None)]
    for i, (vname, vemail, contact, reply) in enumerate(rooms):
        con.execute(
            "INSERT INTO showcase_venue_pitches (artist_id, showcase_id, "
            " venue_name, venue_email, contact_name, subject, yes_count, "
            " sent, created_at, reply_token, reply, replied_at, agreed_pay, "
            " agreed_start_time, agreed_end_time) "
            "VALUES (?,?,?,?,?,?,?,1,datetime('now'),?,?,?,?,?,?)",
            (aid, sid, vname, vemail, contact,
             "The Harbor Lights would like to play your room",
             17, f"demo-token-{i}", reply,
             "2026-12-20 10:00:00" if reply else None,
             450.0 if reply else None,
             "20:00" if reply else None,
             "23:00" if reply else None))
    con.commit()
    con.close()
    return sid


def seed_paid_history(db_path, venue_email=VENUE["email"]):
    """Give the venue (and the act) a settled past, so the money tabs
    have something true to render.

    Billing History, Upcoming, Earnings History and the payout summary
    are all views over `transactions`, so this writes the rows a real
    booking leaves behind rather than stubbing any endpoint: a
    `venue_charge` PARENT for what the venue was charged, and an
    `artist_payout` CHILD for what the act received. The two numbers
    differ by the platform fee and that is the whole point of the
    Payments video, so the fee is computed with the REAL function
    against the REAL settings instead of being typed in -- a seeded
    number that disagreed with the product would be the one thing in
    these videos that is not true.

    Only PAST gigs are settled. A gig that has not happened cannot have
    been charged, and `Upcoming` is exactly the rows that have not been.
    """
    import sys
    sys.path.insert(0, "/opt/gigsfill")
    from backend.services import platform_fees as pf

    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    settings = {r["setting_key"]: r["setting_value"] for r in
                con.execute("SELECT setting_key, setting_value "
                            "FROM platform_settings").fetchall()}
    vid, vuser = con.execute(
        "SELECT v.id, v.user_id FROM venues v JOIN users u ON u.id = v.user_id "
        "WHERE u.email = ?", (venue_email,)).fetchone()

    rows = con.execute(
        "SELECT g.id, g.date, g.pay, g.artist_id, a.user_id AS auser "
        "FROM gigs g LEFT JOIN artists a ON a.id = g.artist_id "
        "WHERE g.venue_id = ? AND g.artist_id IS NOT NULL "
        "  AND date(g.date) < date('now') ORDER BY g.date", (vid,)).fetchall()

    made = 0
    for r in rows:
        pay_cents = int(round(float(r["pay"] or 0) * 100))
        if pay_cents <= 0:
            continue
        fee = pf.gross_fee_cents(pay_cents, settings)
        fee = fee[0] if isinstance(fee, (tuple, list)) else fee
        charged = pay_cents + fee
        when = f"{r['date']} 17:00:00"
        con.execute(
            "INSERT INTO transactions (gig_id, from_user_id, to_user_id, "
            " amount_cents, venue_charge_cents, artist_payout_cents, "
            " commission_cents, transaction_type, status, artist_id, "
            " scheduled_process_at, processed_at, created_at, notes) "
            "VALUES (?,?,?,?,?,?,?,'venue_charge','charged',?,?,?,?,?)",
            # artist_id is NULL on a venue_charge -- that is the real
            # shape (CLAUDE.md: "NULL on every such row"), and it is
            # also what keeps the pair legal: `idx_transactions_gig_artist`
            # is UNIQUE(gig_id, artist_id) for any status that is not
            # cancelled, so a parent and its child cannot both name the
            # act. Writing the act on both is what a first draft did,
            # and the index refused it outright.
            # The REAL column shape, copied from `_create_booking_transaction`
            # rather than guessed: on the venue_charge PARENT
            # `amount_cents` is the gig pay, `venue_charge_cents` is pay
            # plus fee, and `artist_payout_cents` is 0. A first draft put
            # the charged total in `amount_cents`, which made Billing
            # History render a Platform Fee of $0.00 beside a total that
            # plainly included one -- a seeded number contradicting the
            # narration being read over it.
            (r["id"], vuser, None, pay_cents, charged, 0, fee,
             None, when, when, when, "Gig payment"))
        con.execute(
            "INSERT INTO transactions (gig_id, from_user_id, to_user_id, "
            " amount_cents, venue_charge_cents, artist_payout_cents, "
            " commission_cents, transaction_type, status, artist_id, "
            " scheduled_process_at, processed_at, created_at, notes) "
            "VALUES (?,?,?,?,?,?,?,'artist_payout','paid',?,?,?,?,?)",
            # ...and the child is its mirror: venue_charge_cents 0,
            # artist_payout_cents the full posted pay, because
            # `platform_fee_artist_percent` is 0.
            (r["id"], vuser, r["auser"], pay_cents, 0, pay_cents, fee,
             r["artist_id"], when, when, when, "Artist payout"))
        made += 1
    con.commit()
    con.close()
    return made


@contextlib.contextmanager
def running(keep=False, port=PORT):
    """A built, seeded, dealt instance, torn down on the way out."""
    if not _free(port):
        raise RuntimeError(f"port {port} is busy")
    work = pathlib.Path(tempfile.mkdtemp(prefix="gf-demo-"))
    db = work / "demo.db"
    proc = None
    try:
        build_db(db)
        proc, base = start(db, port)
        accounts = seed(base, db)
        mark_set_up(db)
        stage = deal_month(db)
        available_gigs = seed_availability(db)
        seed_showcase(db)
        seed_roster(db)
        band_days = seed_band_days_off(db)
        settled = (0 if os.environ.get("GF_NO_PAID_SEED")
                   else seed_paid_history(db))

        class Demo:
            pass
        demo = Demo()
        demo.base_url, demo.db_path = base, db
        demo.server_log = getattr(proc, "_gf_log", None)
        demo.venue, demo.artist = accounts["venue"], accounts["artist"]
        demo.password = PASSWORD
        demo.empty_friday = stage["empty_friday"]
        # Open nights that already have acts marked available, soonest
        # first -- the Gig Line-Up board's content for a curate video.
        demo.available_gigs = available_gigs
        demo.band_days = band_days
        demo.settled_gigs = settled
        # Looked up here rather than through /api/me in the page: that
        # fetch raced the post-login navigation and died with "execution
        # context was destroyed" half the time.
        con = sqlite3.connect(str(db))
        demo.venue_id = con.execute("SELECT id FROM venues LIMIT 1").fetchone()[0]
        demo.artist_id = con.execute(
            "SELECT id FROM artists WHERE name = ?",
            (ARTIST["artist_name"],)).fetchone()[0]
        con.close()
        yield demo
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if keep:
            print(f"demo database kept at {db}")
        else:
            subprocess.run(["rm", "-rf", str(work)], check=False)


if __name__ == "__main__":
    # Smoke test: stand one up, print what is in it, tear it down.
    with running() as demo:
        con = sqlite3.connect(str(demo.db_path))
        for q in ("SELECT COUNT(*) FROM users",
                  "SELECT COUNT(*) FROM artists",
                  "SELECT COUNT(*) FROM venues",
                  "SELECT COUNT(*) FROM gigs",
                  "SELECT COUNT(*) FROM gigs WHERE status = 'booked'"):
            print(f"{q:50s} {con.execute(q).fetchone()[0]}")
        con.close()
        print("venue login:", demo.venue["email"], "/", demo.password)
        print("base url:", demo.base_url)
