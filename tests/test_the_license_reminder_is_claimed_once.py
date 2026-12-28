"""The PRO license expiry reminder: who hears, when, and how often.

2026-12-23, the owner, having just asked for licenses a venue can add
itself: *"In addition, we could add a simple alert system, that the user
can check for each row, send me an email and notification in the Activity
Center, that this license is expiring, renew now. Default this setting as
on, so the user is reminded that this license is expiring."*

FOUR properties, and three of them are the ones this repo keeps getting
wrong.

**The claim is the rate limit, and it cannot drift.** Every notice is an
`INSERT OR IGNORE` into `pro_license_alerts` on `(pro_license_id,
expiration_date, tier)` BEFORE anything is sent. `remind_unfinalized_picks`
was deleted on 2026-12-06 for exactly this: its claim key was the soonest
unsent pick's gig id, so the anchor ADVANCED whenever the front night moved
and a venue got roughly one email a day, each legitimately claiming a key
nothing had claimed before. A per-entity claim keyed on something that moves
is not a rate limit. This key moves only when the venue sets a new expiry
date, which is precisely when the next cycle should re-arm.

**The tier is the tightest threshold CROSSED, not an exact day.** An exact
match is one tick wide: a scheduler restart loses that notice outright and
nothing says so (`send_availability_reminders`, 2026-10-05). It is bounded
below by `EXPIRED_GRACE_DAYS` so the first sweep after this deploy does not
mail every venue about every stale date it has ever typed.

**The clock is the VENUE's.** `expiration_date` is a bare date and this
droplet runs UTC, 5-8 hours ahead of every US venue, so from about 4pm
Pacific the UTC date has already rolled over. The rows span venues, so the
SQL bound is widened and each row is then measured against its own venue's
today -- a widened bound ALONE adds a stale day rather than losing one,
which is half a fix. Every date here is built relative to the real UTC date
and the instant is injected, because a window test that reads the real clock
either passes vacuously or fails for eight hours a night.

**One email per venue per tick**, not one per license: a room carrying
ASCAP, BMI and SESAC on one renewal date would otherwise get three in the
same minute, which is how a true reminder gets filtered along with the next
one.
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from backend.services import pro_license as pl

VENUE = 8901
USER = 8801
# Chicago: UTC-6, so noon UTC is 06:00 local on the SAME date and 02:00 UTC
# is 20:00 local on the day BEFORE. Both are used below.
_UTC_TODAY = datetime.utcnow().date()


def _d(days):
    """A date `days` from the real UTC today, which is what the widened SQL
    bound is computed against. Pinning a literal date instead would put
    every row outside that bound and the sweep would report nothing due --
    passing against any bug in it."""
    return (_UTC_TODAY + timedelta(days=days)).strftime("%Y-%m-%d")


def _noon():
    return datetime(_UTC_TODAY.year, _UTC_TODAY.month, _UTC_TODAY.day, 12, 0)


def _late():
    """02:00 UTC, which is 20:00 YESTERDAY in Chicago."""
    return datetime(_UTC_TODAY.year, _UTC_TODAY.month, _UTC_TODAY.day, 2, 0)


@pytest.fixture(scope="module")
def real_schema():
    """A database built by production's own `setup_database()`.

    Not `tests/conftest.py`'s hand-written fixture, and the reason is
    specific to this feature: `pro_license_alerts` IS the rate limit, so a
    test running without that table does not merely skip the claim -- the
    `no such table` raises inside the per-venue `except`, which logs a
    warning and reports *"nothing was due"*. Every assertion below would
    pass against a sweep that sends nothing at all.

    Same subprocess trick the sibling fixtures use, for the same reason:
    `backend/db.py` reads `GIGSFILL_DB_PATH` once, at import.
    """
    import os
    import pathlib
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-prolic-")
    path = os.path.join(tmp, "prolic.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    yield sessionmaker(bind=engine)
    engine.dispose()


def _raw(session_factory):
    import sqlite3
    url = str(session_factory.kw["bind"].url)
    conn = sqlite3.connect(url.replace("sqlite:///", ""), timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


@pytest.fixture
def room(real_schema, monkeypatch):
    """One venue with a reachable email, and nothing sent or notified for
    real. `real_schema` is module-scoped, so this seeds idempotently and
    clears this venue's licenses AND its claim rows -- otherwise the second
    test inherits the first one's claim and silently sends nothing, which
    looks exactly like the feature being broken."""
    import backend.payout_scheduler as ps

    sent = []
    notes = []
    # `**_kw`: the real `_send_html_email` grows keywords -- it gained
    # `template_key` on 2026-12-28 -- and a fixed-arity stub turns every
    # such addition into a red suite that says nothing about the code.
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda settings, to, subject, body, **_kw:
                        sent.append({"to": to, "subject": subject, "body": body}))
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps._nsvc, "notify_venue_team",
                        lambda db, vid, key, title, msg, **kw:
                        notes.append({"venue": vid, "key": key,
                                      "title": title, "msg": msg}) or 1)

    db = real_schema()
    db.execute(text("""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
        VALUES (:u, 'Pat', 'Licensing', 'venue@license.test', 'h')"""),
        {"u": USER})
    db.execute(text("""
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (:v, :u, 'License Hall', 'Nashville', 'TN', 'America/Chicago')"""),
        {"v": VENUE, "u": USER})
    db.execute(text("DELETE FROM pro_license_alerts WHERE venue_id = :v"),
               {"v": VENUE})
    db.execute(text("DELETE FROM pro_licenses WHERE venue_id = :v"), {"v": VENUE})
    db.commit()
    db.close()

    conn = _raw(real_schema)
    yield {"conn": conn, "sent": sent, "notes": notes}
    conn.close()


def _license(conn, pro, expires, alerts=1):
    conn.execute(
        "INSERT INTO pro_licenses (venue_id, pro_name, expiration_date, "
        "expiry_alerts) VALUES (?, ?, ?, ?)", (VENUE, pro, expires, alerts))
    conn.commit()
    return conn.execute("SELECT id FROM pro_licenses WHERE venue_id = ? "
                        " AND pro_name = ?", (VENUE, pro)).fetchone()[0]


def _run(conn, now=None):
    from backend.payout_scheduler import remind_expiring_pro_licenses
    return remind_expiring_pro_licenses(conn, now=now or _noon())


# ── it fires, once, with the right words ────────────────────────────────

def test_a_license_thirty_days_out_earns_one_email_and_one_activity_row(room):
    conn, sent, notes = room["conn"], room["sent"], room["notes"]
    _license(conn, "ASCAP", _d(25))

    assert _run(conn) == 1
    assert [s["to"] for s in sent] == ["venue@license.test"]
    body = sent[0]["body"]
    assert "ASCAP" in body
    assert _d(25) in body, "the expiry date is not in the email"
    assert "{{" not in body, (
        f"an unsubstituted variable shipped: {body.split('{{')[1][:40]}")
    assert "ASCAP" in sent[0]["subject"]
    # The Activity Center half, stamped for the VENUE side by
    # `notify_venue_team` -- an unstamped row shows on the artist page too.
    assert len(notes) == 1
    assert notes[0]["venue"] == VENUE
    assert notes[0]["key"] == "pro_license_expiring"
    assert "ASCAP" in notes[0]["msg"]
    assert "PRO Licensing" in notes[0]["msg"], (
        "the row has to say where to change the date, or it is a dead end")


def test_the_same_tier_is_never_sent_twice(room):
    """The whole rate limit. This sweep runs HOURLY."""
    conn, sent = room["conn"], room["sent"]
    _license(conn, "ASCAP", _d(25))

    assert _run(conn) == 1
    for _ in range(5):
        assert _run(conn) == 0
    assert len(sent) == 1
    rows = conn.execute(
        "SELECT tier FROM pro_license_alerts WHERE venue_id = ?",
        (VENUE,)).fetchall()
    assert [r[0] for r in rows] == ["30"]


def test_each_tier_fires_once_as_the_date_approaches(room):
    """Thirty days, then a week, then the day it lapses -- three notices
    per renewal cycle and no more."""
    conn, sent = room["conn"], room["sent"]
    # One license whose expiry sits 25 days out; the sweep is then run as
    # if from three different days by moving the DATE rather than the
    # clock, which keeps every row inside the widened SQL bound.
    lid = _license(conn, "ASCAP", _d(25))
    assert _run(conn) == 1

    conn.execute("UPDATE pro_licenses SET expiration_date = ? WHERE id = ?",
                 (_d(5), lid))
    conn.commit()
    assert _run(conn) == 1, "the 7-day notice did not fire"

    conn.execute("UPDATE pro_licenses SET expiration_date = ? WHERE id = ?",
                 (_d(-1), lid))
    conn.commit()
    assert _run(conn) == 1, "the expired notice did not fire"

    assert _run(conn) == 0
    assert len(sent) == 3
    tiers = sorted(r[0] for r in conn.execute(
        "SELECT tier FROM pro_license_alerts WHERE pro_license_id = ?",
        (lid,)).fetchall())
    assert tiers == ["30", "7", "expired"], tiers


def test_a_renewal_re_arms_every_tier(room):
    """The key names the expiration DATE, so pushing the renewal out by a
    year legitimately starts a new cycle. A claim keyed on the license
    alone would go quiet for ever after the first notice."""
    conn, sent = room["conn"], room["sent"]
    lid = _license(conn, "ASCAP", _d(25))
    assert _run(conn) == 1
    assert _run(conn) == 0

    conn.execute("UPDATE pro_licenses SET expiration_date = ? WHERE id = ?",
                 (_d(390), lid))
    conn.commit()
    assert _run(conn) == 0, "a year out is not a reminder"

    conn.execute("UPDATE pro_licenses SET expiration_date = ? WHERE id = ?",
                 (_d(20), lid))
    conn.commit()
    assert _run(conn) == 1, "the new cycle's 30-day notice did not fire"
    assert len(sent) == 2


# ── when it must stay quiet ─────────────────────────────────────────────

def test_a_license_far_out_earns_nothing(room):
    conn = room["conn"]
    _license(conn, "ASCAP", _d(200))
    assert _run(conn) == 0
    assert room["sent"] == []


def test_a_license_with_no_date_earns_nothing(room):
    """The reminder has nothing to read. Every field in that panel is
    optional and most live rows have no date at all."""
    conn = room["conn"]
    conn.execute("INSERT INTO pro_licenses (venue_id, pro_name) VALUES (?, ?)",
                 (VENUE, "ASCAP"))
    conn.execute("INSERT INTO pro_licenses (venue_id, pro_name, expiration_date) "
                 "VALUES (?, ?, '')", (VENUE, "BMI"))
    conn.commit()
    assert _run(conn) == 0
    assert room["sent"] == []


def test_a_date_that_is_not_a_date_is_skipped_and_does_not_stop_the_venue(room):
    """A legacy or imported value. It must not take the licenses beside it
    down with it."""
    conn = room["conn"]
    conn.execute("INSERT INTO pro_licenses (venue_id, pro_name, expiration_date) "
                 "VALUES (?, 'SESAC', 'whenever')", (VENUE,))
    conn.commit()
    _license(conn, "ASCAP", _d(25))
    assert _run(conn) == 1
    assert "ASCAP" in room["sent"][0]["body"]


def test_an_unticked_row_is_never_reminded(room):
    """The switch is the venue's own answer, per row. It is the only
    preference this sender consults -- there is no `email_preferences`
    type, because the tick box beside the date IS the setting."""
    conn = room["conn"]
    _license(conn, "ASCAP", _d(25), alerts=0)
    assert _run(conn) == 0
    assert room["sent"] == []
    assert conn.execute("SELECT COUNT(*) FROM pro_license_alerts "
                        " WHERE venue_id = ?", (VENUE,)).fetchone()[0] == 0


def test_a_date_long_past_is_not_dug_up(room):
    """`EXPIRED_GRACE_DAYS`. Without the floor, the first sweep after this
    shipped would mail every venue about every stale date it had ever
    typed -- and one venue really does carry a date eight days past."""
    conn = room["conn"]
    _license(conn, "ASCAP", _d(-(pl.EXPIRED_GRACE_DAYS + 5)))
    assert _run(conn) == 0
    assert room["sent"] == []


def test_a_tombstoned_venue_is_not_mailed(room):
    conn = room["conn"]
    _license(conn, "ASCAP", _d(25))
    conn.execute("UPDATE venues SET deleted_at = '2026-01-01' WHERE id = ?",
                 (VENUE,))
    conn.commit()
    try:
        assert _run(conn) == 0
        assert room["sent"] == []
    finally:
        conn.execute("UPDATE venues SET deleted_at = NULL WHERE id = ?", (VENUE,))
        conn.commit()


# ── one email, however many licenses ────────────────────────────────────

def test_three_licenses_on_one_date_are_one_email(room):
    """Not three. A room carrying ASCAP, BMI and SESAC renews them
    together, and three emails in the same minute is how a true reminder
    gets filtered along with the next one."""
    conn, sent, notes = room["conn"], room["sent"], room["notes"]
    for pro in ("ASCAP", "BMI", "SESAC"):
        _license(conn, pro, _d(20))

    assert _run(conn) == 1
    assert len(sent) == 1
    assert len(notes) == 1
    body = sent[0]["body"]
    for pro in ("ASCAP", "BMI", "SESAC"):
        assert pro in body, f"{pro} is missing from the one email"
    assert "2 other license" in notes[0]["msg"], notes[0]["msg"]
    # All three are still claimed individually, or the two that did not
    # name the subject would fire again next hour.
    assert conn.execute("SELECT COUNT(*) FROM pro_license_alerts "
                        " WHERE venue_id = ?", (VENUE,)).fetchone()[0] == 3


def test_the_subject_names_the_soonest(room):
    conn, sent = room["conn"], room["sent"]
    _license(conn, "ASCAP", _d(25))
    _license(conn, "BMI", _d(3))
    assert _run(conn) == 1
    assert "BMI" in sent[0]["subject"], sent[0]["subject"]


def test_a_venue_added_license_is_reminded_like_any_other(room):
    """The whole reason the two halves shipped together: *"things they want
    to keep track of"* is a thing with an expiry date."""
    conn, sent = room["conn"], room["sent"]
    _license(conn, "Jukebox license", _d(10))
    assert _run(conn) == 1
    assert "Jukebox license" in sent[0]["body"]


def test_a_name_with_markup_in_it_is_escaped(room):
    """`payout_scheduler._render_vars` does NOT escape, unlike the three
    other renderers in this tree -- so anything composed here is escaped on
    the way in, and a venue's own license name reaches a real inbox."""
    conn, sent = room["conn"], room["sent"]
    _license(conn, "<b>x</b>", _d(10))
    assert _run(conn) == 1
    assert "<b>x</b>" not in sent[0]["body"]
    assert "&lt;b&gt;x&lt;/b&gt;" in sent[0]["body"]


# ── the clock ───────────────────────────────────────────────────────────

def test_the_day_is_counted_on_the_venues_own_clock(room):
    """At 02:00 UTC it is still YESTERDAY in Nashville, so a license
    expiring 31 days from the UTC date is 32 days out for this venue and
    has crossed nothing. Read on the UTC clock it would be 31 -- also
    nothing -- so the case that separates them is the boundary itself:
    30 days from the UTC date is 31 for the venue, and tier 30 must NOT
    fire.

    Direction matters. Reading a venue-local date on a UTC clock is
    over-inclusive here, which sends a reminder a day early; the same
    mistake on an upcoming-gigs query is under-inclusive and silently
    sends nobody anything."""
    conn = room["conn"]
    _license(conn, "ASCAP", _d(30))
    assert _run(conn, now=_late()) == 0, (
        "the sweep counted the days on the UTC clock, so this venue is "
        "being reminded a day early")
    # Noon UTC is the same date in Nashville, so the same row is due.
    assert _run(conn, now=_noon()) == 1


def test_the_widened_bound_is_narrowed_per_row(room):
    """A widened SQL bound on its own is HALF a fix -- it adds a stale day
    rather than losing one. The row below is inside the widened ceiling
    (30 days + a day of slack) and 31 days out for the venue, so only the
    per-row narrowing can keep it quiet."""
    conn = room["conn"]
    _license(conn, "ASCAP", _d(31))
    assert _run(conn) == 0
    assert room["sent"] == []


def test_the_bounds_come_from_the_shared_helpers(room):
    """Pinned as source, because a hand-rolled `date('now')` bound would
    pass every behavioral test above -- the widening is only visible at the
    boundary, and the boundary moves."""
    import ast
    import inspect

    from backend import payout_scheduler as ps
    src = inspect.getsource(ps.remind_expiring_pro_licenses)
    body = ast.get_source_segment(src, ast.parse(src).body[0]) or src
    body = "\n".join(l for l in body.splitlines() if not l.strip().startswith("#"))
    assert "utc_floor(" in body and "utc_ceiling(" in body, (
        "the widened bound stopped coming from `venue_clock`")
    assert "date('now'" not in body and 'date("now"' not in body, (
        "SQL is being asked for the time again")
    assert "venue_today(" in body, "the per-row narrowing is gone"


# ── the claim comes first ───────────────────────────────────────────────

def test_nothing_is_sent_before_the_claim_is_committed(room):
    """Two reasons, and both have cost this repo an incident: two scheduler
    processes must not both send (the INSERT is atomic; a SELECT would not
    be), and an uncommitted write held across a send deadlocks against
    `_log_email`, which opens its own session per message (2026-12-07).

    A POSITION, because both orders send exactly one email."""
    import ast
    import inspect

    from backend import payout_scheduler as ps
    src = inspect.getsource(ps.remind_expiring_pro_licenses)
    body = ast.get_source_segment(src, ast.parse(src).body[0]) or src
    claim = body.find("INSERT OR IGNORE INTO pro_license_alerts")
    commit = body.find("conn.commit()", claim)
    send = body.find("_send_html_email(")
    assert 0 < claim < commit < send, (claim, commit, send)


def test_a_venue_with_no_reachable_email_still_claims(room):
    """Otherwise the sweep retries it every hour for ever. The log line
    says so rather than the claim being skipped."""
    conn = room["conn"]
    _license(conn, "ASCAP", _d(25))
    conn.execute("UPDATE venues SET user_id = NULL WHERE id = ?", (VENUE,))
    conn.commit()
    try:
        _run(conn)
        assert room["sent"] == []
        assert conn.execute("SELECT COUNT(*) FROM pro_license_alerts "
                            " WHERE venue_id = ?", (VENUE,)).fetchone()[0] == 1
    finally:
        conn.execute("UPDATE venues SET user_id = ? WHERE id = ?", (USER, VENUE))
        conn.commit()


def test_one_bad_venue_does_not_stop_the_next(room, monkeypatch):
    """Per-venue isolation, like `process_payouts_now`'s loop. Before
    2026-11-18 a defect on one venue's row skipped every venue after it."""
    import backend.payout_scheduler as ps
    conn, sent = room["conn"], room["sent"]
    _license(conn, "ASCAP", _d(25))
    conn.execute("""INSERT OR IGNORE INTO users (id, first_name, last_name,
                    email, password) VALUES (8802, 'Sam', 'Two',
                    'two@license.test', 'h')""")
    conn.execute("""INSERT OR IGNORE INTO venues (id, user_id, venue_name, city,
                    state, timezone) VALUES (8902, 8802, 'Second Hall',
                    'Nashville', 'TN', 'America/Chicago')""")
    conn.execute("DELETE FROM pro_licenses WHERE venue_id = 8902")
    conn.execute("DELETE FROM pro_license_alerts WHERE venue_id = 8902")
    conn.execute("INSERT INTO pro_licenses (venue_id, pro_name, expiration_date) "
                 "VALUES (8902, 'BMI', ?)", (_d(10),))
    conn.commit()

    real = ps.venue_today

    def _boom(c, vid, **kw):
        if vid == VENUE:
            raise RuntimeError("bad row")
        return real(c, vid, **kw)

    monkeypatch.setattr(ps, "venue_today", _boom)
    try:
        assert _run(conn) == 1, "the second venue was skipped"
        assert [s["to"] for s in sent] == ["two@license.test"]
    finally:
        conn.execute("DELETE FROM pro_licenses WHERE venue_id = 8902")
        conn.execute("DELETE FROM pro_license_alerts WHERE venue_id = 8902")
        conn.commit()


# ── it is wired in, and it is a template ────────────────────────────────

def test_the_sweep_runs_on_the_hourly_beat():
    """A sender nothing calls is the inert shape this repo has shipped
    before. Pinned on the scheduler's own source, not on an import."""
    import re as _re
    src = open('backend/scheduler.py').read()
    # Comments stripped FIRST. A mutation commenting the call out leaves the
    # substring in the file, so a plain `find` reads a commented-out call as
    # a live one -- which is exactly the mutant that survived this test's
    # first draft. The `//`-and-`#` lesson, for the fourth time.
    code = _re.sub(r'#.*', '', src)
    assert "remind_expiring_pro_licenses" in code, (
        "the sweep is not reached from the hourly beat at all")
    i = code.find("_run(_remind_expiring_pro_licenses")
    assert i > 0, "the sweep is defined in the scheduler and never run"
    # The presence half: this stripper still finds the siblings beside it.
    assert "_run(_remind_unpublished_drafts" in code


def test_the_email_is_a_template_an_admin_can_read():
    """The owner's standing rule: *"all communications to users should be
    in email templates so I can always see what is going out to all the
    users of gigsfill."*"""
    from backend.email_templates import TEMPLATES
    key = "venue_pro_license_expiring"
    assert key in TEMPLATES
    body = TEMPLATES[key]["body"]
    assert "{{licenses_html}}" in body
    assert "{{settings_url}}" in body
    # Composed HTML, so the key has to end `_html` -- that suffix is how
    # `email_html_safe.HTML_SAFE_SUFFIXES` tells all four renderers not to
    # escape it.
    from backend.email_html_safe import is_safe_key
    assert is_safe_key("licenses_html")
    # Positive flags, never an inverted section: there is no `{{^var}}`
    # pass and a nested section mails as literal text.
    assert "{{^" not in body
    assert body.count("{{#any_expired}}") == 1
    assert body.count("{{#all_future}}") == 1
    assert "{{#expired}}" not in body


def test_both_flags_are_supplied_as_a_pair():
    """One condition, two positive flags. Supplying only one leaves the
    other section open on exactly the state it should close."""
    import inspect

    from backend import payout_scheduler as ps
    src = inspect.getsource(ps.remind_expiring_pro_licenses)
    assert '"any_expired"' in src and '"all_future"' in src


def test_the_link_lands_on_the_panel_the_sentence_names():
    """A link that lands anywhere else is the dead end this email exists to
    avoid, and `switchTab` returns SILENTLY on a name it does not know --
    so a wrong one shows the calendar with nothing to say it failed.

    The first version of this test asserted the literal `tab=emails`,
    which is the BUG: the tab's address is `emailcenter` (its panel is
    `#emailcenter-tab`) while its LABEL reads "Email Center", the same
    label-versus-address split as `lineup` and as `?tab=tax` for
    `#taxes-tab`. Pinning the literal pinned the dead link and went red
    when it was fixed -- `test_review_gate.py`'s mistake with
    `date('now')`, again. So the tab name is READ OUT of the URL the
    sender builds and checked against the page, which cannot drift
    whatever either of them is called."""
    import inspect
    import re as _re

    from backend import payout_scheduler as ps
    src = inspect.getsource(ps.remind_expiring_pro_licenses)
    html = open('app/venue-create-gigs.html').read()

    # JOIN IMPLICIT CONCATENATIONS FIRST. Both links are built as adjacent
    # f-string literals with the query on the NEXT source line, so a scan of
    # the raw source sees `venue-create-gigs.html` with nothing after it and
    # reads a complete link as a bare base -- the trap
    # `test_the_calendar_link_names_the_act.py` records, where five of seven
    # mutations survived a first version for exactly this reason.
    joined = _re.sub(r"[\"']\s*\n\s*f?[\"']", "", src)
    links = _re.findall(r"venue-create-gigs\.html[^\"'<>]*", joined)
    assert links, "the reminder no longer links anywhere"
    seen = 0
    for link in links:
        m = _re.search(r"tab=([a-z_]+)", link)
        assert m, f"a reminder link names no tab: {link}"
        tab = m.group(1)
        assert f'id="{tab}-tab"' in html, (
            f"?tab={tab} is not a panel on venue-create-gigs.html")
        sub = _re.search(r"sub=([a-z_]+)", link)
        assert sub, f"a reminder link names no sub-tab: {link}"
        assert f"switchEmailSubTab('{sub.group(1)}'" in html, (
            f"&sub={sub.group(1)} is not a sub-tab button on that page")
        assert "venue_id=" in link, (
            f"the panel cannot resolve a venue for itself: {link}")
        seen += 1
    # BOTH links -- the template variable and the fallback body. The
    # fallback is what a fresh database sends, and it had its own copy of
    # the dead tab name.
    assert seen >= 2, f"expected the settings_url and the fallback, saw {seen}"
    assert 'id="ec-licensing"' in html


@pytest.mark.parametrize("tier,days,wants", [
    ("expired", 0, "expires today"),
    ("expired", -3, "has expired"),
    ("7", 4, "within a week"),
    ("30", 20, "within 30 days"),
])
def test_one_speller_for_how_a_tier_reads(tier, days, wants):
    """Three surfaces say it -- the subject, the body and the in-app line.
    Three wordings of one state read as three different states."""
    assert wants in pl.tier_phrase(tier, days)
