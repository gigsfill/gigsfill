"""Two acts played; the venue was told about one.

2026-11-18. The owner, before a paid multi-slot test booking: *"multi slot
gigs, venue should always see all artists on gig, emails and everywhere."*

A multi-act night is stored as one `gigs` row with one `gig_slots` row per
act. Every venue-facing surface that asked "who is the artist on this gig?"
got **one** answer, and which one depended on where it asked:

  * **`gigs.artist_id`** -- the legacy single-slot column. It is NULL on a
    gig booked slot-by-slot. The venue's own iCal feed named one act on a
    two-act night and *nobody at all* on gig 759, where it is NULL.
  * **the first row of a slot query** -- the review-request email, which
    asked "How was Fifty Proof?" and never mentioned Fridays Past. Its
    dedup key was the gig alone, so the second act was never asked about by
    email at all. The "already reviewed" check ran on that first act too: a
    venue that had rated the opener on some earlier night got no email for
    this one, headliner included.
  * **`transactions.artist_id` on a `venue_charge`** -- NULL on all ten such
    rows in the database, because the parent is the venue's charge and the
    acts hang off it as `artist_payout` children. Two emails read it:
      - `venue_ach_processing` printed the literal word "Artist" as the act's
        name, on every ACH charge, one act or two.
      - `_send_charge_failed_email` resolved the payee to NULL and so
        emailed **nobody** -- the message telling an artist "the venue's card
        bounced for good and we have suspended them" has never been sent.

The frontend was already slot-aware throughout -- calendar bubbles, the day
list, the gig modal, the hover card all render per slot. Every defect was
server side.

`services/gig_artists.py` is now the single answer. Note the naming: a
*lineup* in this codebase is a band format (Solo / Duo / Trio / Full Band)
and the gig emails carry a row labelled "Lineup" meaning exactly that, so
the bill of acts is "artists" here.
"""
import re
import sqlite3

import pytest
from sqlalchemy import text

from backend.services import gig_artists as ga


# ── the formatters, on plain dicts ────────────────────────────────────────

TWO = [
    {"slot_number": 1, "artist_id": 10, "artist_name": "Fifty Proof",
     "status": "booked", "start_time": "19:00", "end_time": "20:00"},
    {"slot_number": 2, "artist_id": 3, "artist_name": "Fridays Past",
     "status": "booked", "start_time": "20:00", "end_time": "22:00"},
]
ONE = TWO[:1]


def test_name_list_reads_as_a_sentence():
    assert ga.name_list(ONE) == "Fifty Proof"
    assert ga.name_list(TWO) == "Fifty Proof and Fridays Past"
    assert ga.name_list(TWO + [dict(TWO[0], artist_id=9, artist_name="Third")]) \
        == "Fifty Proof, Fridays Past and Third"
    assert ga.name_list([]) == ""
    assert ga.name_list([], empty="the artist") == "the artist"


def test_an_open_slot_is_not_an_act():
    slots = TWO + [{"slot_number": 3, "artist_id": None, "status": "open",
                    "is_open": True, "start_time": "22:00", "end_time": "23:00"}]
    assert ga.name_list(slots) == "Fifty Proof and Fridays Past"
    assert ga.names(slots) == ["Fifty Proof", "Fridays Past"]


def test_the_ics_line_names_every_act_with_its_slot_and_time():
    # One act keeps the wording the feed always had.
    assert ga.ics_line(ONE) == "Artist: Fifty Proof"
    line = ga.ics_line(TWO)
    assert line.startswith("Artists: ")
    assert "Slot 1 Fifty Proof (7:00 PM – 8:00 PM)" in line
    assert "Slot 2 Fridays Past (8:00 PM – 10:00 PM)" in line
    assert ga.ics_line([]) == ""


def test_one_act_and_no_open_slots_renders_no_block_at_all():
    """So every single-act email reads exactly as it did before this landed."""
    assert ga.artists_block(ONE) == ""
    assert ga.artists_block([]) == ""


def test_the_block_names_both_acts_and_marks_the_one_in_hand():
    html = ga.artists_block(TWO, highlight_artist_id=3)
    assert "Fifty Proof" in html and "Fridays Past" in html
    assert "Slot 1" in html and "Slot 2" in html
    # The marker sits on the highlighted act, not the first one.
    before, _, after = html.partition("this booking")
    assert "Fridays Past" in before and "Fifty Proof" not in after


def test_an_open_slot_shows_as_open_rather_than_being_dropped():
    html = ga.artists_block(ONE + [{"slot_number": 2, "artist_id": None,
                                    "status": "open", "is_open": True}])
    assert "not yet booked" in html
    assert "Fifty Proof" in html


def test_a_slot_awaiting_the_venue_says_so():
    html = ga.artists_block(TWO + [dict(TWO[0], slot_number=3, artist_id=9,
                                        artist_name="Pending Act",
                                        status="pending_venue_approval")])
    assert "awaiting your approval" in html


def test_a_name_with_markup_in_it_cannot_reach_the_inbox_as_markup():
    html = ga.artists_block([dict(TWO[0], artist_name='<img src=x onerror=alert(1)>'),
                             TWO[1]])
    assert "<img" not in html
    assert "&lt;img" in html


def test_note_text_adds_the_per_act_figure_the_charge_email_needs():
    html = ga.artists_block([dict(TWO[0], note_text="$10.00"),
                             dict(TWO[1], note_text="$15.00")])
    assert "$10.00" in html and "$15.00" in html


# ── reading them off a gig ────────────────────────────────────────────────

def test_slots_on_returns_both_acts_in_stage_order(db, seed_multi_slot_gig):
    slots = ga.slots_on(db, seed_multi_slot_gig["gig_id"])
    assert [s["slot_number"] for s in slots] == [1, 2]
    assert ga.name_list(slots) == "Alice Band and Charlie Solo"


def test_slots_on_ignores_a_gig_whose_only_artist_is_the_legacy_column(
        db, seed_booked_gig):
    """A single-slot legacy gig has no `gig_slots` row in this fixture, and
    the helper says so rather than inventing one from `gigs.artist_id` --
    production backfills a slot row for every gig, and reading the legacy
    column is the bug this module exists to end."""
    assert ga.slots_on(db, seed_booked_gig["gig_id"]) == []


def test_a_cancelled_slot_leaves_the_bill(db, seed_multi_slot_gig):
    """What the cancellation email reads. `cancel_slot` NULLs the slot and
    commits before it calls the dispatch layer, so by then the cancelled act
    is gone and its slot is open."""
    gid = seed_multi_slot_gig["gig_id"]
    db.execute(text("UPDATE gig_slots SET artist_id = NULL, status = 'open' "
                    "WHERE id = :sid"), {"sid": seed_multi_slot_gig["slot1_id"]})
    db.commit()
    v = ga.email_vars(db, gid, include_open=True, min_taken=1,
                      heading="Still on this date")
    assert v["artist_names"] == "Charlie Solo"
    assert "Alice Band" not in v["artists_block"]
    assert "not yet booked" in v["artists_block"]


def test_cancelling_the_last_act_suppresses_the_block(db, seed_multi_slot_gig):
    """"Slots on this date: Open, Open" under a Gig Cancelled headline tells
    the venue nothing it did not just do itself."""
    gid = seed_multi_slot_gig["gig_id"]
    db.execute(text("UPDATE gig_slots SET artist_id = NULL, status = 'open' "
                    "WHERE gig_id = :g"), {"g": gid})
    db.commit()
    assert ga.email_vars(db, gid, include_open=True, min_taken=1)["artists_block"] == ""
    # ...but with no floor, the open slots do render.
    assert ga.email_vars(db, gid, include_open=True)["artists_block"] != ""


def test_email_vars_never_overwrites_artist_name(db, seed_multi_slot_gig):
    """`artist_name` means "the one act THIS email is about" in forty-odd
    templates. The bill is a separate variable on purpose."""
    v = ga.email_vars(db, seed_multi_slot_gig["gig_id"])
    assert "artist_name" not in v
    assert set(v) == {"artists_block", "artist_names", "artist_count"}


def test_the_raw_connection_reader_agrees_with_the_session_one(
        db, seed_multi_slot_gig):
    """`scheduler.py` and `payout_scheduler.py` hold a DB-API cursor, not a
    session. Two readers that disagree is the shape of the original bug."""
    from tests.conftest import _raw_sqlite
    raw = _raw_sqlite(db)
    gid = seed_multi_slot_gig["gig_id"]
    via_session = ga.slots_on(db, gid)
    via_raw = ga.slots_on_raw(raw, gid)
    assert [s["artist_name"] for s in via_raw] == [s["artist_name"] for s in via_session]
    assert ga.name_list(via_raw) == "Alice Band and Charlie Solo"


def test_taken_applies_the_same_status_rule_to_rows_a_route_loaded(db):
    rows = [
        {"artist_id": 1, "artist_name": "A", "status": "booked"},
        {"artist_id": 2, "artist_name": "B", "status": "pending_venue_approval"},
        {"artist_id": 3, "artist_name": "C", "status": "cancelled"},
        {"artist_id": None, "artist_name": None, "status": "open"},
    ]
    assert ga.name_list(ga.taken(rows)) == "A and B"


# ── the templates ─────────────────────────────────────────────────────────

def _tpl(key):
    from backend.email_templates import TEMPLATES
    return TEMPLATES[key]


@pytest.mark.parametrize("key", [
    "venue_gig_booked",          # which slot filled, and the rest of the night
    "venue_gig_cancelled",       # who is still on the date
    "venue_review_request",      # a rate button per act
    "venue_payment_charged",     # the receipt: who got what
    # `venue_ach_processing` was here -- the venue's "Bank payment
    # started" notice. Removed 2026-11-21 at the owner's request ("venue
    # got two emails, only need the final payment processed one"), so
    # there is no template left to check. See
    # tests/test_settlement_emails_ask_once.py.
])
def test_every_venue_gig_email_carries_the_bill(key):
    assert "{{artists_block}}" in _tpl(key)["body"], key


def test_the_review_email_asks_about_all_of_them_in_its_subject():
    t = _tpl("venue_review_request")
    assert "{{artist_names}}" in t["subject"]
    assert "{{artist_name}}" not in t["subject"].replace("{{artist_names}}", "")
    assert "{{review_buttons}}" in t["body"]
    # The single hard-coded button is gone; one per act replaces it.
    assert "Leave a Review</a>" not in t["body"]


def test_the_charge_email_pluralises_who_was_notified():
    assert "{{artists_notified}}" in _tpl("venue_payment_charged")["body"]
    assert "The artist has been notified." not in _tpl("venue_payment_charged")["body"]


def test_the_block_is_allowed_through_as_markup():
    """Both keys carry pre-built HTML. Off the allowlist, `render_template`
    escapes them and the venue sees `<table style=...>` as text -- the exact
    failure that put `venue_address_link` on this list."""
    from backend.email_service import EmailService
    assert "artists_block" in EmailService._HTML_SAFE_KEYS
    assert "review_buttons" in EmailService._HTML_SAFE_KEYS


def test_a_rendered_block_survives_render_template_as_markup(db, seed_multi_slot_gig):
    from backend.email_service import EmailService
    es = EmailService.__new__(EmailService)
    v = ga.email_vars(db, seed_multi_slot_gig["gig_id"])
    out = es.render_template("X{{artists_block}}Y", v)
    assert "<table" in out and "&lt;table" not in out


def test_one_rate_button_per_act_each_to_its_own_link():
    # One renderer, in review_links beside the tokens: the sweep and both
    # settlement emails all call it (2026-11-18).
    from backend.routes.review_links import rate_buttons_html
    html = rate_buttons_html([("Fifty Proof", "https://x/?token=A"),
                              ("Fridays Past", "https://x/?token=B")])
    assert html.count("<a href=") == 2
    assert "Rate Fifty Proof" in html and "Rate Fridays Past" in html
    assert "token=A" in html and "token=B" in html


def test_a_rate_button_cannot_carry_markup_in_the_act_name():
    from backend.routes.review_links import rate_buttons_html
    html = rate_buttons_html([('<b>x</b>', "https://x/?token=A")])
    assert "<b>" not in html and "&lt;b&gt;" in html


# ── the review sweep, end to end on a real schema ─────────────────────────

# Set by the `fresh` fixture, for the few tests that need a SECOND
# connection to prove a write was committed rather than merely visible to
# the connection that made it.
_FRESH_PATH = []


def _platform_today():
    """Today in the PLATFORM's timezone, which is the clock the code uses.

    2026-11-19: three tests in this suite failed for eight hours a night and
    nobody had seen it, because they seeded gig dates with `date.today()` —
    the process clock, and this server runs UTC — while
    `review_links.platform_now` compares against `America/Los_Angeles`.
    Between UTC midnight and Pacific midnight the two disagree by a day, so
    a gig seeded "today" was tomorrow as far as the code was concerned and
    `gig_has_ended` correctly answered False. The assertion failing read
    `'2026-11-19 01:00' < '2026-11-18 16:14'`.

    Seed with the clock the code reads, or the test is asking a different
    question after 16:00 Pacific than it asks at noon.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo
    return _dt.datetime.now(ZoneInfo("America/Los_Angeles")).date()


@pytest.fixture(scope="module")
def fresh():
    """A database built by production's own `setup_database()`.

    In a SUBPROCESS, because `backend/db.py` reads its path once at import
    and other test modules already hold references into it. The review sweep
    takes a raw cursor and opens its own session, so the fixture schema (a
    hand-maintained subset) is not enough -- it touches `review_link_tokens`,
    `venue_reviews` and `platform_settings` as well.
    """
    import os
    import pathlib
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-acts-")
    path = os.path.join(tmp, "acts.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    _FRESH_PATH[:] = [path]
    yield {"path": path, "Session": sessionmaker(bind=engine)}
    engine.dispose()


@pytest.fixture
def night(fresh):
    """Seed a completed two-act night and hand back its connection.

    Closed on teardown: the fixture database is one file shared by every
    test in this module, and a connection left open with a transaction on
    it locks the next test out.
    """
    opened = []

    def _seed(gig_id, days_ago=3):
        opened.append(_seed_two_act_night(fresh["path"], days_ago, gig_id))
        return opened[-1]

    yield _seed
    for c in opened:
        c.close()


def _seed_two_act_night(path, days_ago=3, gig_id=9001):
    """A completed two-act night, each side with a real email address."""
    import datetime as _dt
    d = (_platform_today() - _dt.timedelta(days=days_ago)).isoformat()
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript(f"""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
        VALUES (9101, 'Vee', 'Nue', 'venue@example.test', 'h'),
               (9102, 'Op', 'Ener', 'opener@example.test', 'h'),
               (9103, 'Head', 'Liner', 'headliner@example.test', 'h');
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
        VALUES (9201, 9101, 'The Test Room', 'Nashville', 'TN');
        INSERT OR IGNORE INTO artists (id, user_id, name, city, state)
        VALUES (9301, 9102, 'Fifty Proof', 'Nashville', 'TN'),
               (9302, 9103, 'Fridays Past', 'Nashville', 'TN');
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status,
                          title, is_multi_slot)
        VALUES ({gig_id}, 9201, '{d}', '19:00', '22:00', 0, 'booked',
                'Live Music', 1);
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '19:00', '20:00', 10.00, 'booked', 9301),
               ({gig_id * 10 + 2}, {gig_id}, 2, '20:00', '22:00', 15.00, 'booked', 9302);
    """)
    # One venue and two artists are shared by every test in this module,
    # and `artist_reviews` is keyed on (venue, artist) -- NOT on the gig.
    # So a rating left by an earlier test correctly suppresses the ask for
    # that act on every later night, which is the rule working as intended
    # and a silent precondition for anything that follows. Cleared at seed
    # time so each test states its own starting point.
    conn.execute("DELETE FROM artist_reviews WHERE venue_id = 9201")
    conn.commit()
    return conn


class _Recorder:
    """Stands in for EmailService: records, never sends."""
    sent = []

    def __init__(self, db=None):
        pass

    # `**kw`: the real method grew `venue_id=` on 2026-12-04 (the
    # demo-venue delivery guard). A fixed-arity fake raises TypeError.
    def send_notification_email(self, user_email, user_id, notification_type,
                                variables=None, **kw):
        _Recorder.sent.append({"to": user_email, "type": notification_type,
                               "vars": dict(variables or {})})
        return True


@pytest.fixture
def run_sweep(fresh, monkeypatch):
    """`process_review_requests` against the fresh DB, with mail intercepted."""
    import backend.db as bdb
    import backend.email_service as bes
    import backend.routes.review_links as rl
    import backend.scheduler as sch

    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])
    monkeypatch.setattr(bes, "EmailService", _Recorder)
    monkeypatch.setattr(rl, "generate_review_token",
                        lambda **kw: f"TOK-{kw['direction']}-{kw['artist_id']}")

    def _go(conn):
        _Recorder.sent = []
        sch.process_review_requests(conn.cursor(), {})
        return list(_Recorder.sent)
    return _go


def _venue_mails(sent, gig_id):
    """Scoped to one night: the sweep runs over the whole database and the
    module-scoped fixture keeps every night an earlier test seeded."""
    return [m for m in sent if m["type"] == "venue_review_request"
            and m["vars"].get("gig_id") == str(gig_id)]


def test_the_venue_gets_one_email_naming_both_acts(night, run_sweep):
    conn = night(9001)
    sent = run_sweep(conn)

    mails = _venue_mails(sent, 9001)
    assert len(mails) == 1, [m["type"] for m in sent]
    v = mails[0]["vars"]
    assert mails[0]["to"] == "venue@example.test"
    assert v["artist_names"] == "Fifty Proof and Fridays Past"
    assert "Fifty Proof" in v["artists_block"] and "Fridays Past" in v["artists_block"]
    assert v["review_buttons"].count("<a href=") == 2
    assert "TOK-venue_rates_artist-9301" in v["review_buttons"]
    assert "TOK-venue_rates_artist-9302" in v["review_buttons"]


def test_each_act_gets_its_own_dedup_row_so_a_rerun_is_silent(night, run_sweep):
    conn = night(9002)
    run_sweep(conn)
    keys = [r[0] for r in conn.execute(
        "SELECT notification_key FROM gig_email_log WHERE gig_id = 9002 "
        "AND notification_key LIKE 'venue_review_request%' ORDER BY 1")]
    assert keys == ["venue_review_request:9301", "venue_review_request:9302"]
    # Second pass: nothing more to ask about.
    assert _venue_mails(run_sweep(conn), 9002) == []


def test_rating_the_opener_elsewhere_still_gets_the_headliner_asked_about(
        night, run_sweep):
    """The bug: `already_reviewed_v` ran on whichever act the query returned
    first, so one past rating of the opener silenced the whole night."""
    conn = night(9003)
    conn.execute("INSERT INTO artist_reviews "
                 "(venue_id, artist_id, reviewer_user_id, rating) "
                 "VALUES (9201, 9301, 9101, 5)")
    conn.commit()

    mails = _venue_mails(run_sweep(conn), 9003)
    assert len(mails) == 1
    v = mails[0]["vars"]
    assert v["artist_names"] == "Fridays Past"
    assert v["review_buttons"].count("<a href=") == 1
    assert "Rate Fridays Past" in v["review_buttons"]
    # The whole night is still shown, so the venue sees who played.
    assert "Fifty Proof" in v["artists_block"]


def test_both_acts_are_asked_to_rate_the_venue(night, run_sweep):
    """The artist half was already per-artist. Pinned so the rewrite of the
    venue half cannot have broken it."""
    conn = night(9004)
    sent = run_sweep(conn)
    artist = sorted(m["to"] for m in sent
                    if m["type"] == "artist_review_request"
                    and m["vars"].get("gig_id") == "9004")
    assert artist == ["headliner@example.test", "opener@example.test"]


def test_a_legacy_whole_gig_row_is_honoured_rather_than_re_asked(night, run_sweep):
    """Rows written under the old one-per-gig key still exist. Treating them
    as "not sent" would re-mail every act on every gig still in the window."""
    conn = night(9005)
    conn.execute("INSERT INTO gig_email_log (gig_id, venue_id, notification_key) "
                 "VALUES (9005, 9201, 'venue_review_request')")
    conn.commit()
    assert _venue_mails(run_sweep(conn), 9005) == []


# ── the venue's own calendar feed ─────────────────────────────────────────

@pytest.fixture
def ical_gig(db, seed_multi_slot_gig, monkeypatch):
    """A two-act night with `gigs.artist_id` NULL, which is what a gig booked
    slot-by-slot actually looks like (gig 759 in production).

    The date is pushed into the future because the feed only carries
    `date >= date('now','-1 day')`.
    """
    import datetime as _dt
    monkeypatch.setenv("GIGSFILL_SECRET_KEY", "k" * 64)
    gid = seed_multi_slot_gig["gig_id"]
    soon = (_platform_today() + _dt.timedelta(days=3)).isoformat()
    db.execute(text("UPDATE gigs SET artist_id = NULL, date = :d, title = NULL, "
                    "artist_type = 'Live Band' WHERE id = :g"),
               {"d": soon, "g": gid})
    db.commit()
    return seed_multi_slot_gig


def _venue_feed(db, venue_id):
    import types

    from backend.routes import gigs as grt
    resp = grt.venue_ical(venue_id=venue_id, token=None,
                          user=types.SimpleNamespace(id=2), db=db)
    return resp.body.decode()


def test_the_venue_feed_names_every_act_not_the_legacy_column(db, ical_gig):
    """It read `gigs.artist_id`, so this feed named NOBODY on a gig booked
    slot by slot -- the column is NULL there -- and one act of two when it
    was set."""
    ics = _venue_feed(db, ical_gig["venue_id"])
    assert "Alice Band" in ics and "Charlie Solo" in ics


def test_the_feed_summary_carries_both_acts(db, ical_gig):
    """SUMMARY is the only line most calendar apps show in a month view."""
    ics = _venue_feed(db, ical_gig["venue_id"]).replace("\r\n ", "")
    summary = [l for l in ics.split("\r\n") if l.startswith("SUMMARY:")]
    assert len(summary) == 1, summary
    assert "Alice Band and Charlie Solo" in summary[0]


def test_the_feed_description_gives_each_act_its_slot_and_time(db, ical_gig):
    ics = _venue_feed(db, ical_gig["venue_id"]).replace("\r\n ", "")
    desc = [l for l in ics.split("\r\n") if l.startswith("DESCRIPTION:")][0]
    assert "Slot 1 Alice Band" in desc
    assert "Slot 2 Charlie Solo" in desc


def test_a_one_act_feed_keeps_the_wording_it_always_had(db, ical_gig):
    db.execute(text("DELETE FROM gig_slots WHERE slot_number = 2 AND gig_id = :g"),
               {"g": ical_gig["gig_id"]})
    db.commit()
    ics = _venue_feed(db, ical_gig["venue_id"]).replace("\r\n ", "")
    desc = [l for l in ics.split("\r\n") if l.startswith("DESCRIPTION:")][0]
    assert "Artist: Alice Band" in desc
    assert "Slot 1" not in desc


# ── the money emails ──────────────────────────────────────────────────────
#
# A paid multi-act night is ONE `venue_charge` parent with one
# `artist_payout` child per act, and `artist_id` is NULL on the parent --
# true of all ten such rows in production. Two emails read it.

def _seed_paid_night(conn, gig_id, parent_id):
    """A charged two-act night: one parent, two payout children."""
    conn.executescript(f"""
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status,
             amount_cents, venue_charge_cents, artist_payout_cents,
             commission_cents)
        VALUES ({parent_id}, {gig_id}, NULL, 'venue_charge', 'charged',
                2500, 2750, 0, 250);
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status,
             amount_cents, venue_charge_cents, artist_payout_cents,
             commission_cents, parent_transaction_id, to_user_id)
        VALUES ({parent_id + 1}, {gig_id}, 9301, 'artist_payout', 'scheduled',
                1000, 0, 1000, 0, {parent_id}, 9102),
               ({parent_id + 2}, {gig_id}, 9302, 'artist_payout', 'scheduled',
                1500, 0, 1500, 0, {parent_id}, 9103);
    """)
    conn.commit()
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM transactions WHERE id = ?",
                        (parent_id,)).fetchone()


@pytest.fixture
def mail_spy(monkeypatch):
    """Record what payout_scheduler would have sent."""
    import backend.payout_scheduler as ps
    out = []
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda settings, to, subject, body, **_kw: out.append(
                            {"to": to, "subject": subject, "body": body}))
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: True)
    return out


def test_a_permanently_failed_charge_reaches_every_artist(night, mail_spy):
    """This reached NOBODY. Called with the parent row, where `artist_id` and
    `to_user_id` are both NULL, it resolved the payee to NULL and
    `_get_entity_emails(conn, 'artist', None)` returned nothing -- so the
    email telling an artist the venue's card bounced for good has never
    been sent."""
    import backend.payout_scheduler as ps
    conn = night(9101)
    txn = _seed_paid_night(conn, 9101, 95001)

    ps._send_charge_failed_email(conn, txn, "card_declined")

    assert sorted(m["to"] for m in mail_spy) == [
        "headliner@example.test", "opener@example.test"]
    # Each is addressed by their own name, not the other's.
    byto = {m["to"]: m["body"] for m in mail_spy}
    assert "Hi Fifty Proof," in byto["opener@example.test"]
    assert "Hi Fridays Past," in byto["headliner@example.test"]
    assert "card_declined" in byto["opener@example.test"]


def test_a_failed_charge_on_a_child_row_still_reaches_that_one_artist(
        night, mail_spy):
    """The fallback path: a child row carries its own `artist_id`."""
    import backend.payout_scheduler as ps
    conn = night(9102)
    _seed_paid_night(conn, 9102, 95010)
    conn.row_factory = sqlite3.Row
    child = conn.execute("SELECT * FROM transactions WHERE id = 95011").fetchone()

    ps._send_charge_failed_email(conn, child, "insufficient_funds")
    assert [m["to"] for m in mail_spy] == ["opener@example.test"]


def test_the_charge_receipt_breaks_the_total_out_per_act(night, mail_spy):
    """`{{pay}}` on this email is the COMBINED figure -- right as a total,
    useless as a receipt when two acts split it."""
    import backend.payout_scheduler as ps
    conn = night(9104)
    txn = _seed_paid_night(conn, 9104, 95030)

    ps._send_venue_charged_email(conn, txn, 9201)

    assert [m["to"] for m in mail_spy] == ["venue@example.test"]
    body = mail_spy[0]["body"]
    assert "$10.00" in body and "$15.00" in body     # per act
    assert "27.50" in body                            # and the total still
    assert "Both artists have been notified." in body
    assert "{{" not in body


def test_a_one_act_charge_receipt_keeps_its_singular_wording(night, mail_spy):
    import backend.payout_scheduler as ps
    conn = night(9105)
    conn.execute("DELETE FROM gig_slots WHERE gig_id = 9105 AND slot_number = 2")
    txn = _seed_paid_night(conn, 9105, 95040)
    conn.execute("DELETE FROM transactions WHERE id = 95042")
    conn.commit()

    ps._send_venue_charged_email(conn, txn, 9201)
    body = mail_spy[0]["body"]
    assert "The artist has been notified." in body
    # One act and no open slots renders no block at all.
    assert "Who played, and what each was paid" not in body


# ── the booking and cancellation emails ───────────────────────────────────

def _real_render():
    from backend.email_service import EmailService
    return EmailService.render_template, EmailService._HTML_SAFE_KEYS


_REAL_RENDER, _REAL_SAFE_KEYS = _real_render()


class _DispatchRecorder(_Recorder):
    """EmailService for the dispatch layer.

    `send_booking_emails` goes through `send_notification_email`, but the
    cancellation path renders the template itself and calls `_smtp_send`
    directly -- so this carries the SMTP attributes that path reads, and
    real `get_template` / `render_template` so the body under test is the
    body a venue would receive.
    """
    enabled = True
    smtp_server = "smtp.invalid"
    smtp_port = 587
    smtp_username = "x@invalid"
    smtp_password = "p"
    from_name = "GigsFill"
    from_email = "booking@invalid"
    _HTML_SAFE_KEYS = _REAL_SAFE_KEYS

    def get_template(self, key):
        from backend.email_templates import TEMPLATES
        return TEMPLATES.get(key)

    # Bound to the REAL implementation at import, before the fixture
    # replaces the name `backend.email_service.EmailService` with this
    # class -- resolving it at call time recurses into this method.
    def render_template(self, template, variables):
        return _REAL_RENDER(self, template, variables)


@pytest.fixture
def dispatch_spy(monkeypatch):
    """Records the notification calls AND the rendered messages."""
    import backend.email_service as bes
    import backend.services.email_dispatch as ed
    sent_msgs = []
    monkeypatch.setattr(bes, "EmailService", _DispatchRecorder)
    monkeypatch.setattr(bes, "_smtp_send",
                        lambda host, port, user, pw, msg, **_kw: sent_msgs.append(msg))
    monkeypatch.setattr(bes, "smtp_pooling_supported", lambda: False)
    monkeypatch.setattr(ed, "smtp_pooling_supported", lambda: False, raising=False)
    # `**k` rather than a copy of the signature. 2026-11-19: this stub
    # pinned the old three-argument shape, so adding `gig_id` made the real
    # caller raise TypeError -- and `send_booking_emails` catches and logs,
    # so the symptom was a booking email that silently never sent. A stub
    # that mirrors a signature has to be updated with it; one that accepts
    # anything cannot drift.
    monkeypatch.setattr(ed, "_fetch_venue_detail_vars",
                        lambda db, venue_id, **k: {})
    monkeypatch.setattr(ed, "_pays_vars", lambda *a, **k: {})
    _Recorder.sent = []
    return {"calls": _Recorder.sent, "msgs": sent_msgs}


def _vars_for(spy, ntype):
    return [m["vars"] for m in spy["calls"] if m["type"] == ntype]


def _body_to(spy, to_email):
    """The one rendered body sent to this address. Both sides of a
    cancellation render "Gig Cancelled", so the recipient is the only
    reliable way to pick the venue's copy out."""
    out = [m.get_payload()[0].get_payload(decode=True).decode()
           for m in spy["msgs"] if m["To"] == to_email]
    assert len(out) == 1, [m["To"] for m in spy["msgs"]]
    return out[0]


def test_the_booking_email_shows_the_venue_the_whole_night(
        db, seed_multi_slot_gig, dispatch_spy):
    """The email is about one booking, and says so -- but on a multi-act
    night the venue also needs to see who else is on the date."""
    from backend.services.email_dispatch import send_booking_emails
    send_booking_emails(db, seed_multi_slot_gig["gig_id"],
                        slot_id=seed_multi_slot_gig["slot2_id"])

    body = _body_to(dispatch_spy, "bob@test.com")   # the venue owner
    assert "Gig Booked" in body
    assert "Who&#x27;s playing this date" in body
    # Both acts, with the one this email is about marked.
    assert "Alice Band" in body and "Charlie Solo" in body
    before, _, after = body.partition("this booking")
    assert "Charlie Solo" in before.rsplit("Slot", 1)[-1]
    assert "{{" not in body


def test_a_cancellation_shows_the_venue_who_is_still_on_the_date(
        db, seed_multi_slot_gig, dispatch_spy):
    """Read after the slot is freed: `cancel_slot` NULLs it and commits
    before calling the dispatch layer."""
    from backend.services.email_dispatch import send_cancellation_emails
    gid = seed_multi_slot_gig["gig_id"]
    db.execute(text("UPDATE gig_slots SET artist_id = NULL, status = 'open' "
                    "WHERE id = :s"), {"s": seed_multi_slot_gig["slot1_id"]})
    db.commit()

    send_cancellation_emails(db, {
        "id": gid, "venue_id": seed_multi_slot_gig["venue_id"],
        "artist_id": seed_multi_slot_gig["artist_alice"],
        "artist_name": "Alice Band", "venue_name": "Bobs Bar",
        "date": "2026-11-17", "start_time": "18:00", "end_time": "20:00",
    }, cancellation_reason="van broke down", cancelled_by="artist")

    # The rendered body the venue would actually receive.
    body = _body_to(dispatch_spy, "bob@test.com")
    assert "Gig Cancelled" in body
    assert "Still on this date" in body
    assert "Charlie Solo" in body                     # who is left
    assert "not yet booked" in body                   # and the slot reopened
    # The one act this email is about is still named at the top.
    assert "Alice Band" in body.split("Still on this date")[0]
    # ...and is NOT on the remaining bill.
    assert "Alice Band" not in body.split("Still on this date")[1]


# ── the review ask rides the settlement, not a clock ──────────────────────
#
# 2026-11-18, the owner: *"shouldn't it fire as soon as the gig is settled,
# at 5pm the day after? this is when the venue is charged, and payments are
# handled, it would make sense that the emails fire as soon as this process
# is done."*
#
# They were right about the clock. The venue is charged the day AFTER the
# gig at `payout_time` (platform default 17:00, per the venue's own zone),
# and the sweep fired 12 hours after the gig ENDED -- 10:00 the next
# morning for a 22:00 show. So the platform asked "how was the show?" about
# SEVEN HOURS BEFORE it took the money for it, in an email of its own,
# and then sent the payment emails separately later.
#
# What they were missing is that there is no settlement event on every
# gig. A FREE-TRIAL venue's night produces `free_trial` rows and the payout
# sweep skips it; a SELF-PAY venue's produces a `self_pay_fee` accrual for
# the monthly invoice. Neither sends a payment email at all. So the ask
# cannot hang off settlement alone -- the time sweep has to stay as the
# only mechanism those nights have, which is also the mechanism that asked
# about last night's free-trial gig.

def _owes_review(conn, gig_id, artist_id, side="venue"):
    return bool(conn.execute(
        "SELECT 1 FROM gig_email_log WHERE gig_id = ? AND notification_key = ?",
        (gig_id, f"{side}_review_request:{artist_id}")).fetchone())


def test_a_full_service_gig_is_not_asked_before_its_charge_settles(
        night, run_sweep):
    """The seven-hour race. A venue_charge row still waiting to fire means
    the money email is coming, and it carries the ask."""
    conn = night(9201)
    _seed_paid_night(conn, 9201, 96010)
    conn.execute("UPDATE transactions SET status = 'scheduled' WHERE id = 96010")
    conn.commit()

    assert _venue_mails(run_sweep(conn), 9201) == []
    assert not _owes_review(conn, 9201, 9301)


@pytest.mark.parametrize("state", ["processing", "charge_retry", "charge_processing"])
def test_nor_while_the_charge_is_mid_flight(night, run_sweep, state):
    """`processing` is the atomic claim, `charge_retry` a card that bounced
    and will be tried again, `charge_processing` an ACH debit still
    clearing -- in all three the payment email has yet to go out."""
    # Each case needs its own gig AND its own transaction ids: the first
    # cut spaced the parents by 1 and three runs of (id, id+1, id+2)
    # collided, so two of the three failed on a duplicate key rather than
    # on the thing under test.
    _i = ["processing", "charge_retry", "charge_processing"].index(state)
    gid = 9210 + _i
    parent = 96200 + _i * 10
    conn = night(gid)
    _seed_paid_night(conn, gid, parent)
    conn.execute("UPDATE transactions SET status = ? WHERE id = ?", (state, parent))
    conn.commit()
    assert _venue_mails(run_sweep(conn), gid) == []


def test_a_charge_that_failed_for_good_does_not_bury_the_ask(night, run_sweep):
    """The night still happened. Once the charge can no longer succeed the
    sweep is the only thing left to ask, so it must not hold forever."""
    conn = night(9220)
    _seed_paid_night(conn, 9220, 96030)
    conn.execute("UPDATE transactions SET status = 'payment_failed' WHERE id = 96030")
    conn.commit()
    assert len(_venue_mails(run_sweep(conn), 9220)) == 1


def test_a_free_trial_night_is_still_asked_on_the_clock(night, run_sweep):
    """No venue_charge row exists, so nothing is ever going to settle and no
    payment email will ever fire. This sweep is all these nights have --
    and it is what asked about gig 759."""
    conn = night(9230)
    conn.executescript("""
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES (96040, 9230, 9301, 'free_trial', 'free_trial', 1000, 0, 1000, 0),
               (96041, 9230, 9302, 'free_trial', 'free_trial', 1500, 0, 1500, 0);
    """)
    conn.commit()
    mails = _venue_mails(run_sweep(conn), 9230)
    assert len(mails) == 1
    assert mails[0]["vars"]["artist_names"] == "Fifty Proof and Fridays Past"


def test_a_self_pay_night_is_asked_on_the_clock_too(night, run_sweep):
    conn = night(9240)
    conn.execute("""INSERT INTO transactions
        (id, gig_id, artist_id, transaction_type, status, amount_cents,
         venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES (96050, 9240, 9301, 'self_pay_fee', 'fee_accrued', 500, 500, 0, 500)""")
    conn.commit()
    assert len(_venue_mails(run_sweep(conn), 9240)) == 1


def test_the_charge_email_carries_the_ask_and_records_it(night, mail_spy):
    """The venue's half: the email that says the money moved is the email
    that asks, with a button per act."""
    import backend.payout_scheduler as ps
    conn = night(9250)
    txn = _seed_paid_night(conn, 9250, 96060)

    ps._send_venue_charged_email(conn, txn, 9201)

    body = mail_spy[0]["body"]
    # One "Rate Artist" link per slot row, each on its own token
    # (2026-11-21). It used to be "Rate <name>" buttons under a "The night
    # is settled" heading; the names are already in the rows.
    assert body.count("Rate Artist") == 2, body[:400]
    assert "Fifty Proof" in body and "Fridays Past" in body
    assert body.count("/app/review.html?token=") == 2     # a token each
    # Recorded, so the sweep will not ask a second time.
    assert _owes_review(conn, 9250, 9301) and _owes_review(conn, 9250, 9302)


def test_the_payout_email_asks_the_artist_about_the_venue(night, mail_spy):
    import backend.payout_scheduler as ps
    conn = night(9260)
    _seed_paid_night(conn, 9260, 96070)
    conn.row_factory = sqlite3.Row
    child = conn.execute("SELECT * FROM transactions WHERE id = 96071").fetchone()

    ps._send_payout_email(conn, child)

    assert [m["to"] for m in mail_spy] == ["opener@example.test"]
    body = mail_spy[0]["body"]
    assert "How was the venue?" in body
    assert "Rate The Test Room" in body
    assert "/app/review.html?token=" in body
    assert _owes_review(conn, 9260, 9301, side="artist")
    # Only this artist's row — the other act gets its own payout email.
    assert not _owes_review(conn, 9260, 9302, side="artist")


def test_once_the_charge_email_has_asked_the_sweep_stays_quiet(
        night, mail_spy, run_sweep):
    """The two mechanisms must not both fire. This is the case that made
    the dedup key matter."""
    import backend.payout_scheduler as ps
    conn = night(9270)
    txn = _seed_paid_night(conn, 9270, 96080)
    conn.execute("UPDATE transactions SET status = 'charged' WHERE id = 96080")
    conn.commit()

    ps._send_venue_charged_email(conn, txn, 9201)
    assert mail_spy                                    # it really went
    assert _venue_mails(run_sweep(conn), 9270) == []   # and the sweep defers to it


def test_an_ask_that_could_not_be_delivered_is_not_marked_as_made(
        night, monkeypatch):
    """The row is written only after a send. Writing it first would mean a
    transport failure buried the ask for good: the sweep would see the key
    and never retry."""
    import backend.payout_scheduler as ps
    conn = night(9280)
    txn = _seed_paid_night(conn, 9280, 96090)
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda c: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp down")))
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: True)

    ps._send_venue_charged_email(conn, txn, 9201)
    assert not _owes_review(conn, 9280, 9301)
    assert not _owes_review(conn, 9280, 9302)


def test_a_venue_that_switched_off_payment_mail_is_not_marked_either(
        night, mail_spy, monkeypatch):
    """`_pref_enabled` False means nothing was sent, so nothing was asked —
    and the sweep still owes them the ask."""
    import backend.payout_scheduler as ps
    conn = night(9290)
    txn = _seed_paid_night(conn, 9290, 96100)
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: False)

    ps._send_venue_charged_email(conn, txn, 9201)
    assert mail_spy == []
    assert not _owes_review(conn, 9290, 9301)


def test_the_artist_settlement_template_has_somewhere_to_put_the_ask():
    assert "{{review_buttons}}" in _tpl("artist_payment_sent")["body"]


def test_the_venue_settlement_template_asks_inside_the_slot_rows():
    """2026-11-21: the venue's ask moved out of a footer `{{review_buttons}}`
    block and into each slot row of `{{artists_block}}` -- the owner:
    *"instead put the Rate Fridays Past in the Slot area"*. On a two-act
    night the footer gave two stacked buttons the reader had to match back
    to the slots above them."""
    body = _tpl("venue_payment_charged")["body"]
    assert "{{review_buttons}}" not in body, "the footer block is back"
    assert "{{artists_block}}" in body, "there is nowhere to put the ask"


def test_the_artist_template_takes_a_plain_placeholder_not_a_section():
    """`_send_payout_email` substitutes with a plain `str.replace` and never
    runs the `{{#var}}...{{/var}}` renderer, so a section tag there would
    reach the artist as literal text. The heading is built into the HTML
    instead, which is why an empty ask renders nothing."""
    body = _tpl("artist_payment_sent")["body"]
    assert "{{#review_buttons}}" not in body
    from backend.routes.review_links import rate_buttons_html
    assert rate_buttons_html([], heading="How was the venue?") == ""


# ── what the first mutation round of this timing change did not cover ─────

def test_the_artist_half_waits_for_the_charge_too(night, run_sweep):
    """T2. The payout email carries the artist's ask and fires when the
    transfer does, so the sweep must defer on that side as well. Removing
    only this gate left every test passing."""
    conn = night(9301 if False else 9310)
    _seed_paid_night(conn, 9310, 96300)
    conn.execute("UPDATE transactions SET status = 'scheduled' WHERE id = 96300")
    conn.commit()
    sent = run_sweep(conn)
    assert [m for m in sent if m["type"] == "artist_review_request"
            and m["vars"].get("gig_id") == "9310"] == []


def test_the_sweeps_record_is_durable_not_just_visible_to_itself(
        fresh, night, run_sweep):
    """T6. `record_asked` has to commit, and the scheduler hands it a
    CURSOR -- `cursor.commit()` does not exist, so the first cut raised on
    every gig and wrote nothing.

    It escaped mutation because the assertions read the log back through
    the SAME connection that wrote it, which sees its own uncommitted rows.
    A second connection is the honest check, and is what production
    actually needs: the next sweep run is a different process.
    """
    conn = night(9320)
    run_sweep(conn)
    other = sqlite3.connect(fresh["path"], timeout=20)
    try:
        keys = [r[0] for r in other.execute(
            "SELECT notification_key FROM gig_email_log WHERE gig_id = 9320 "
            "AND notification_key LIKE 'venue_review_request%' ORDER BY 1")]
    finally:
        other.close()
    assert keys == ["venue_review_request:9301", "venue_review_request:9302"]


def test_the_payout_email_does_not_ask_the_same_artist_twice(night, mail_spy):
    """T10. A retried transfer calls `_send_payout_email` again (there are
    two call sites, one of them the stalled-transfer retry), and an artist
    already asked must not be asked again."""
    import backend.payout_scheduler as ps
    conn = night(9330)
    _seed_paid_night(conn, 9330, 96310)
    conn.row_factory = sqlite3.Row
    child = conn.execute("SELECT * FROM transactions WHERE id = 96311").fetchone()

    ps._send_payout_email(conn, child)
    assert "Rate The Test Room" in mail_spy[0]["body"]

    mail_spy.clear()
    ps._send_payout_email(conn, child)
    assert mail_spy, "the payment email itself still sends"
    assert "Rate The Test Room" not in mail_spy[0]["body"]


def test_money_still_pending_reads_the_status_not_just_the_type(night):
    """T4 is an EQUIVALENT mutant and this records why: widening the type
    list to include `free_trial` / `self_pay_fee` changes nothing, because
    those rows never carry one of the in-flight statuses. The status filter
    is the load-bearing half, so it is the half pinned here.
    """
    from backend.routes import review_links as rl
    conn = night(9340)
    assert rl.money_still_pending(conn, 9340) is False   # no rows at all

    _seed_paid_night(conn, 9340, 96320)
    for state, expected in (("scheduled", True), ("processing", True),
                            ("charge_retry", True), ("charge_processing", True),
                            ("charged", False), ("paid", False),
                            ("payment_failed", False), ("payment_cancelled", False)):
        conn.execute("UPDATE transactions SET status = ? WHERE id = 96320", (state,))
        conn.commit()
        assert rl.money_still_pending(conn, 9340) is expected, state

    # A free-trial night's rows are a different TYPE and a different
    # STATUS, and must never hold the ask: nothing will ever settle.
    conn.execute("DELETE FROM transactions WHERE gig_id = 9340")
    conn.execute("""INSERT INTO transactions
        (id, gig_id, artist_id, transaction_type, status, amount_cents,
         venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES (96330, 9340, 9301, 'free_trial', 'free_trial', 1000, 0, 1000, 0)""")
    conn.commit()
    assert rl.money_still_pending(conn, 9340) is False


def test_record_asked_accepts_a_cursor_as_well_as_a_connection(night):
    """T6, pinned directly.

    `scheduler.py` passes `cursor` through every one of these functions;
    `payout_scheduler.py` holds a connection. The first cut called
    `conn.commit()` outright and raised `'sqlite3.Cursor' object has no
    attribute 'commit'` on every gig the sweep asked about.

    It escaped mutation through the whole-function tests because
    `process_review_requests` ends with its own `cursor.connection.commit()`,
    which persisted rows the raise had left uncommitted -- the rows survived
    and only a swallowed warning marked the failure. So the contract is
    asserted here rather than inferred from its effects.
    """
    from backend.routes import review_links as rl
    conn = night(9350)
    rl.record_asked(conn.cursor(), 9350, 9201, ["venue_review_request:9301"])
    rl.record_asked(conn, 9350, 9201, ["venue_review_request:9302"])
    other = sqlite3.connect(_FRESH_PATH[0], timeout=20)
    try:
        keys = sorted(r[0] for r in other.execute(
            "SELECT notification_key FROM gig_email_log WHERE gig_id = 9350"))
    finally:
        other.close()
    assert keys == ["venue_review_request:9301", "venue_review_request:9302"]


# ── the section tags four of five render paths were mailing out ───────────
#
# Found while rendering the settlement emails above. Every template this
# module sends carries `{{#var}}...{{/var}}` section tags -- all nine of
# them -- and only `_send_venue_charged_email` expanded them. The other
# four paths did a bare `str.replace` per variable, so the tags reached
# the recipient as literal text with the row always shown:
#
#     {{#artist_type}}  Type  Live Band  {{/artist_type}}
#
# `artist_payment_sent` is one of the four: the email telling an artist
# their money is on its way. It gained those two rows on 2026-11-15 and
# has carried the broken markup since.

def test_render_vars_expands_a_section_when_the_value_is_real():
    from backend.payout_scheduler import _render_vars
    _s, body = _render_vars("x", "{{#a}}IN{{/a}}", {"a": "Live Band"})
    assert body == "IN"


@pytest.mark.parametrize("value", ["", None, "None", "   "])
def test_render_vars_drops_a_section_with_nothing_in_it(value):
    """`str(None)` is what a missing DB column substitutes to, and it is
    not a value -- a "Type: None" row is worse than no row."""
    from backend.payout_scheduler import _render_vars
    _s, body = _render_vars("x", "A{{#a}}IN{{/a}}B", {"a": value})
    assert body == "AB"


def test_render_vars_still_substitutes_plain_placeholders():
    from backend.payout_scheduler import _render_vars
    subj, body = _render_vars("{{a}} here", "<p>{{b}}</p>", {"a": "X", "b": "Y"})
    assert subj == "X here" and body == "<p>Y</p>"


def test_no_render_path_in_the_payout_scheduler_substitutes_by_hand():
    """The structural half. Five sites drifted apart once; this fails if a
    sixth is added that skips the shared renderer."""
    import pathlib
    src = pathlib.Path("/opt/gigsfill/backend/payout_scheduler.py").read_text()
    assert 'body.replace("{{"' not in src
    assert 'subject.replace("{{"' not in src
    assert src.count("_render_vars(") >= 5


def test_the_artist_payment_email_carries_no_template_markup(night, mail_spy):
    import backend.payout_scheduler as ps
    conn = night(9360)
    _seed_paid_night(conn, 9360, 96400)
    conn.row_factory = sqlite3.Row
    child = conn.execute("SELECT * FROM transactions WHERE id = 96401").fetchone()

    ps._send_payout_email(conn, child)
    body = mail_spy[0]["body"]
    assert "{{" not in body and "}}" not in body
    # This gig states no act type, so the guarded row is correctly absent --
    # which is what the tags were FOR and what never worked here.
    assert "Live Band" not in body

    # Now a gig that does state one: the row appears, still with no markup.
    mail_spy.clear()
    conn.execute("UPDATE gigs SET artist_type = 'Live Band', "
                 "band_formats = 'Full Band' WHERE id = 9360")
    conn.commit()
    ps._send_payout_email(conn, child)
    body = mail_spy[0]["body"]
    assert "{{" not in body
    assert "Live Band" in body and "Full Band" in body


def test_both_halves_of_a_failed_transfer_carry_no_template_markup(
        night, mail_spy):
    import backend.payout_scheduler as ps
    conn = night(9380)
    _seed_paid_night(conn, 9380, 96420)
    conn.row_factory = sqlite3.Row
    child = conn.execute("SELECT * FROM transactions WHERE id = 96421").fetchone()
    ps._send_transfer_failed_emails(conn, child, 9201)
    assert mail_spy, "a failed transfer tells both sides"
    for m in mail_spy:
        assert "{{" not in m["body"], m["to"]


def test_a_token_lands_in_the_database_it_was_asked_about(night):
    """`generate_review_token` used to open its OWN connection from the
    process-global `DB_PATH`, whatever connection its caller was holding.

    So a helper driven against a scratch database minted live tokens in the
    PRODUCTION file -- ten of them while this change was being written,
    naming a gig that does not exist there. A token is a credential: it has
    to land in the same database as the gig it names, or it is useless
    there and valid somewhere nobody meant.

    The test is the invariant, not the incident: tokens for this gig exist
    HERE, and the count in the process-global database does not move.
    """
    import sqlite3 as sq3

    from backend.db import DB_PATH
    from backend.routes import review_links as rl

    def _global_count():
        g = sq3.connect(str(DB_PATH), timeout=20)
        try:
            return g.execute("SELECT COUNT(*) FROM review_link_tokens").fetchone()[0]
        except Exception:
            return None
        finally:
            g.close()

    conn = night(9390)
    before = _global_count()
    pending = rl.pending_venue_reviews(conn, 9390, 9201, 9101)
    assert len(pending) == 2

    here = [r[0] for r in conn.execute(
        "SELECT token FROM review_link_tokens WHERE gig_id = 9390")]
    assert len(here) == 2
    for _k, _n, url in pending:
        assert any(t in url for t in here), url

    assert _global_count() == before, "a token leaked into another database"


# ── a token is proof the gig happened, wherever it is minted ──────────────
#
# `submit_review_via_token` is deliberately NOT gated a second time: the
# token IS the evidence. That only holds if nothing can mint one for a night
# that has not been played. Until 2026-11-18 it held because only
# `scheduler.py` minted, inside a query requiring a booked slot and a past
# end time. Moving the minting into `review_links.py` so the settlement
# emails could carry the ask would have left the guarantee resting on which
# caller happened to call -- so it moved into the helpers themselves.

def test_no_token_is_minted_for_a_gig_that_has_not_happened(night):
    from backend.routes import review_links as rl
    conn = night(9400, days_ago=-3)          # three days in the FUTURE
    assert rl.pending_venue_reviews(conn, 9400, 9201, 9101) == []
    assert rl.pending_artist_review(conn, 9400, 9201, 9301, 9102) == []
    assert conn.execute("SELECT COUNT(*) FROM review_link_tokens "
                        "WHERE gig_id = 9400").fetchone()[0] == 0


def test_no_token_for_a_gig_that_ends_later_today(night):
    """The boundary that matters: the gig is TODAY and its end time has not
    passed. A date-only comparison would mint here."""
    import datetime as _dt

    from backend.routes import review_links as rl
    conn = night(9401, days_ago=0)
    conn.execute("UPDATE gigs SET start_time = '23:00', end_time = '23:59' "
                 "WHERE id = 9401")
    conn.commit()
    assert rl.gig_has_ended(conn, 9401) is False
    assert rl.pending_venue_reviews(conn, 9401, 9201, 9101) == []

    # ...and the same gig an hour after it ended does mint.
    conn.execute("UPDATE gigs SET start_time = '00:01', end_time = '00:02' "
                 "WHERE id = 9401")
    conn.commit()
    assert rl.gig_has_ended(conn, 9401) is True
    assert len(rl.pending_venue_reviews(conn, 9401, 9201, 9101)) == 2


def test_a_gig_with_no_end_time_falls_back_to_start_plus_two_hours(night):
    """Matching the sweep's own query, so the two cannot disagree about
    whether a night is over."""
    from backend.routes import review_links as rl
    conn = night(9402, days_ago=0)
    conn.execute("UPDATE gigs SET start_time = '23:30', end_time = NULL "
                 "WHERE id = 9402")
    conn.commit()
    assert rl.gig_has_ended(conn, 9402) is False


def test_an_artist_who_did_not_play_cannot_be_asked_to_review(night):
    """The other half. The venue side only ever walks booked slots; this
    side is handed an `artist_id` and has to check it."""
    from backend.routes import review_links as rl
    conn = night(9403)
    # artist 9302 played; 9999 did not.
    conn.execute("INSERT OR IGNORE INTO artists (id, user_id, name) "
                 "VALUES (9999, 9103, 'Never Played')")
    conn.commit()
    assert len(rl.pending_artist_review(conn, 9403, 9201, 9302, 9103)) == 1
    assert rl.pending_artist_review(conn, 9403, 9201, 9999, 9103) == []


def test_a_cancelled_slot_does_not_earn_its_artist_a_review_token(night):
    from backend.routes import review_links as rl
    conn = night(9404)
    conn.execute("UPDATE gig_slots SET status = 'open', artist_id = NULL "
                 "WHERE gig_id = 9404 AND slot_number = 1")
    conn.commit()
    assert rl.pending_artist_review(conn, 9404, 9201, 9301, 9102) == []
    # The act that did play is still asked.
    assert len(rl.pending_artist_review(conn, 9404, 9201, 9302, 9103)) == 1


def test_an_unreadable_gig_mints_nothing(night):
    """A missing answer must not mint a credential."""
    from backend.routes import review_links as rl
    conn = night(9405)
    assert rl.gig_has_ended(conn, 999999) is False


def test_an_overnight_gig_is_not_asked_about_before_it_has_happened(
        night, monkeypatch):
    """The live instance of the clock bug. Seven gigs in production run past
    midnight (23:00 -> 01:00), and the sweep builds a gig's end as
    `date || ' ' || end_time` -- which for those reads as 01:00 on the
    START date, up to twenty-three hours BEFORE the first act goes on. The
    sweep's "ended at least 12 hours ago" test then passes on the afternoon
    of the gig itself.

    **The clock is injected** (2026-11-20). It was read off the wall, and
    the premise assertion below needs `now` to be past 01:00 local -- so
    this test failed between midnight and 1am Pacific and passed the
    other twenty-three hours. Exactly the trap CLAUDE.md records three
    tests in this repo falling into, found by a full-suite run that
    happened to land at 00:15.
    """
    from backend.routes import review_links as rl
    conn = night(9410, days_ago=0)
    conn.execute("UPDATE gigs SET start_time = '23:00', end_time = '01:00' "
                 "WHERE id = 9410")
    conn.commit()

    gig_date = conn.execute(
        "SELECT date FROM gigs WHERE id = 9410").fetchone()[0]
    # 6pm on the gig's own date: after the naive end string ("01:00" that
    # day) and well before the real one (01:00 the NEXT day). That is the
    # window the bug lived in -- the afternoon of the gig itself.
    monkeypatch.setattr(rl, "platform_now", lambda _c: f"{gig_date} 18:00")

    # Naive string arithmetic — what the SQL does — says it is long over.
    naive = conn.execute(
        "SELECT (date || ' ' || end_time) FROM gigs WHERE id = 9410").fetchone()[0]
    assert naive[:16] < rl.platform_now(conn), "the premise of the bug"

    # The guard rolls it onto the next day and refuses.
    assert rl.gig_has_ended(conn, 9410) is False
    assert rl.pending_venue_reviews(conn, 9410, 9201, 9101) == []
    assert conn.execute("SELECT COUNT(*) FROM review_link_tokens "
                        "WHERE gig_id = 9410").fetchone()[0] == 0


def test_an_overnight_gig_IS_asked_about_once_it_really_has_ended(night):
    from backend.routes import review_links as rl
    conn = night(9411, days_ago=2)
    conn.execute("UPDATE gigs SET start_time = '23:00', end_time = '01:00' "
                 "WHERE id = 9411")
    conn.commit()
    assert rl.gig_has_ended(conn, 9411) is True
    assert len(rl.pending_venue_reviews(conn, 9411, 9201, 9101)) == 2


def test_the_sweep_does_not_ask_about_tonights_overnight_gig(night, run_sweep):
    """End to end through the sweep, which is where it would have shipped."""
    conn = night(9412, days_ago=0)
    conn.execute("UPDATE gigs SET start_time = '23:00', end_time = '01:00' "
                 "WHERE id = 9412")
    conn.commit()
    sent = run_sweep(conn)
    assert [m for m in sent if m["vars"].get("gig_id") == "9412"] == []


# ── exactly once, per side, per act, in every billing mode ────────────────
#
# Two mechanisms can ask now: the settlement emails and the time sweep.
# Two mechanisms is how a venue gets asked twice, or not at all. This is
# the table that says which one covers which night.

def _asks(conn, gig_id):
    return sorted(r[0] for r in conn.execute(
        "SELECT notification_key FROM gig_email_log WHERE gig_id = ? "
        "AND notification_key LIKE '%review_request%'", (gig_id,)))


def test_full_service_is_asked_once_by_the_settlement_emails(
        night, mail_spy, run_sweep):
    """The sweep must not add a second ask, and must not be the one asking."""
    import backend.payout_scheduler as ps
    conn = night(9500)
    txn = _seed_paid_night(conn, 9500, 96500)
    # `_seed_paid_night` lands the parent already `charged`; wind it back to
    # the state a gig is in between the show and the payout hour.
    conn.execute("UPDATE transactions SET status = 'scheduled' WHERE id = 96500")
    conn.commit()

    # Before the charge: the sweep holds off and nobody has been asked.
    assert _venue_mails(run_sweep(conn), 9500) == []
    assert _asks(conn, 9500) == []

    # The charge clears: venue email + both payout emails carry the ask.
    conn.execute("UPDATE transactions SET status = 'charged' WHERE id = 96500")
    conn.commit()
    ps._send_venue_charged_email(conn, txn, 9201)
    conn.row_factory = sqlite3.Row
    for cid in (96501, 96502):
        ps._send_payout_email(
            conn, conn.execute("SELECT * FROM transactions WHERE id = ?",
                               (cid,)).fetchone())

    assert _asks(conn, 9500) == [
        "artist_review_request:9301", "artist_review_request:9302",
        "venue_review_request:9301", "venue_review_request:9302",
    ]

    # And the sweep adds nothing on top.
    before = _asks(conn, 9500)
    sent = run_sweep(conn)
    assert [m for m in sent if m["vars"].get("gig_id") == "9500"] == []
    assert _asks(conn, 9500) == before


def test_a_free_trial_night_is_asked_once_by_the_sweep(night, run_sweep):
    """No payment email exists for these, so the sweep is the only asker --
    and it must still reach every act and both sides."""
    conn = night(9510)
    conn.executescript("""
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES (96510, 9510, 9301, 'free_trial', 'free_trial', 1000, 0, 1000, 0),
               (96511, 9510, 9302, 'free_trial', 'free_trial', 1500, 0, 1500, 0);
    """)
    conn.commit()

    run_sweep(conn)
    assert _asks(conn, 9510) == [
        "artist_review_request:9301", "artist_review_request:9302",
        "venue_review_request:9301", "venue_review_request:9302",
    ]
    # Idempotent.
    before = _asks(conn, 9510)
    assert _venue_mails(run_sweep(conn), 9510) == []
    assert _asks(conn, 9510) == before


def test_a_self_pay_night_is_asked_once_by_the_sweep(night, run_sweep):
    conn = night(9520)
    conn.execute("""INSERT INTO transactions
        (id, gig_id, artist_id, transaction_type, status, amount_cents,
         venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES (96520, 9520, 9301, 'self_pay_fee', 'fee_accrued', 500, 500, 0, 500)""")
    conn.commit()
    run_sweep(conn)
    assert _asks(conn, 9520) == [
        "artist_review_request:9301", "artist_review_request:9302",
        "venue_review_request:9301", "venue_review_request:9302",
    ]


def test_a_night_whose_charge_failed_for_good_is_still_asked_once(
        night, run_sweep):
    """The gig happened. The venue being suspended does not un-play it."""
    conn = night(9530)
    _seed_paid_night(conn, 9530, 96530)
    conn.execute("UPDATE transactions SET status = 'payment_failed' WHERE id = 96530")
    conn.commit()
    run_sweep(conn)
    assert "venue_review_request:9301" in _asks(conn, 9530)
    assert "artist_review_request:9301" in _asks(conn, 9530)
