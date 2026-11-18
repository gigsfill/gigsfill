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
    "venue_ach_processing",      # the same, while the debit clears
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
    from backend.scheduler import _review_buttons_html
    html = _review_buttons_html([(10, "Fifty Proof", "https://x/?token=A"),
                                 (3, "Fridays Past", "https://x/?token=B")])
    assert html.count("<a href=") == 2
    assert "Rate Fifty Proof" in html and "Rate Fridays Past" in html
    assert "token=A" in html and "token=B" in html


def test_a_rate_button_cannot_carry_markup_in_the_act_name():
    from backend.scheduler import _review_buttons_html
    html = _review_buttons_html([(1, '<b>x</b>', "https://x/?token=A")])
    assert "<b>" not in html and "&lt;b&gt;" in html


# ── the review sweep, end to end on a real schema ─────────────────────────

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
    d = (_dt.date.today() - _dt.timedelta(days=days_ago)).isoformat()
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
    conn.commit()
    return conn


class _Recorder:
    """Stands in for EmailService: records, never sends."""
    sent = []

    def __init__(self, db=None):
        pass

    def send_notification_email(self, user_email, user_id, notification_type,
                                variables=None):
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
    soon = (_dt.date.today() + _dt.timedelta(days=3)).isoformat()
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
                        lambda settings, to, subject, body: out.append(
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


def test_the_ach_email_names_the_acts_instead_of_the_word_artist(night, mail_spy):
    """It joined `artists` on `txn.artist_id`, NULL on every parent, so every
    ACH venue read "Bank payment started - Artist gig on ..." -- literally
    the word Artist -- on a one-act night as much as a two-act one."""
    import backend.payout_scheduler as ps
    conn = night(9103)
    txn = _seed_paid_night(conn, 9103, 95020)

    ps._send_venue_ach_processing_email(conn, txn, 9201)

    assert [m["to"] for m in mail_spy] == ["venue@example.test"]
    m = mail_spy[0]
    assert "Fifty Proof and Fridays Past" in m["subject"]
    assert "Artist gig on" not in m["subject"]
    assert "Slot 1" in m["body"] and "Slot 2" in m["body"]
    assert "Fifty Proof" in m["body"] and "Fridays Past" in m["body"]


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
                        lambda host, port, user, pw, msg: sent_msgs.append(msg))
    monkeypatch.setattr(bes, "smtp_pooling_supported", lambda: False)
    monkeypatch.setattr(ed, "smtp_pooling_supported", lambda: False, raising=False)
    monkeypatch.setattr(ed, "_fetch_venue_detail_vars",
                        lambda db, venue_id, gig_notes=None: {})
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
