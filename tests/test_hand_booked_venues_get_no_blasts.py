"""A hand-booking venue gets none of the machinery for the other mode.

2026-11-21, the owner, looking at a published date at a `venue_books`
venue:

    *"Still seeing the 'Remind Artists Now' button at the top, and the
    Next Blast: 1 week notice banner. Since this venue is using the
    different process, these blasts should not be sent out, they should
    not be on the gig modals, etc... The preferences in Settings should
    also be hidden if the venue user chooses this option, they are in
    control of booking, not auto-booking."*

Three layers, and only one of them was ever about the UI:

  1. **The sends.** `process_open_gig_notifications` (which is also the
     only thing that enqueues into the daily digest),
     `process_radius_blast`, and `fire_cancelled_gig_blast` all mailed
     artists "this date is still open -- book it now" at venues where
     `block_direct_booking` then answers 409. The widest of them waives
     frequency limits and reaches every artist within N miles. Gated.
  2. **The offers.** `POST .../remind` is the venue pressing that send by
     hand; the button is hidden AND the endpoint refuses, the same split
     the draft gate directly above it uses.
  3. **The controls.** The Settings rows that configure (1), and the
     approval gate that guards a booking nobody can make.

The direction a mistake runs here is not symmetric, which is why the
tests below check both. A venue wrongly treated as `venue_books` loses
its blasts silently -- nobody is told, and an unfilled Friday is the only
evidence. A venue wrongly treated as `artist_books` mails every act in
range an invitation the platform refuses. Hence `normalize`'s rule, and
hence `venue_books_sql`'s `LOWER(TRIM(...))`: a row stored
`'Venue_Books'` is VENUE_BOOKS to Python, and a bare `=` in SQL would
have disagreed with it in the second direction.

Also here: the artist's way back out (`DELETE .../availability`), because
until today "I'm Available" was a one-way door -- see
`test_availability_is_visible.py` for the read bug that preceded it.
"""
import datetime as _dt
import re
import pathlib
import sqlite3
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _user(uid):
    return types.SimpleNamespace(id=uid)


def _code_only(src: str) -> str:
    """Python with comments and docstrings blanked; SQL literals kept.

    Imported in spirit from `test_booking_mode.py` -- this repo has now
    had NINE checks match their own prose, and every comment in the
    gated queries below names the thing being grepped for.
    """
    import io
    import tokenize

    out, prev_end, prev_type = [], (1, 0), None
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except Exception:
        return src
    for tok in toks:
        if tok.type == tokenize.COMMENT:
            continue
        val = tok.string
        if tok.type == tokenize.STRING and prev_type in (
                None, tokenize.NEWLINE, tokenize.NL, tokenize.INDENT,
                tokenize.DEDENT):
            val = '""'          # a bare string statement: a docstring
        if tok.start[0] > prev_end[0]:
            out.append("\n" * (tok.start[0] - prev_end[0]))
            out.append(" " * tok.start[1])
        elif tok.start[1] > prev_end[1]:
            out.append(" " * (tok.start[1] - prev_end[1]))
        out.append(val)
        prev_end = tok.end
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev_type = tok.type
        else:
            prev_type = tok.type
    return "".join(out)


def _js_code_lines(src: str) -> str:
    """JS with `//` and `/* */` comments stripped. Same reason."""
    out, i, n = [], 0, len(src)
    while i < n:
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


# ── 1. the SQL rule itself ────────────────────────────────────────────

def test_the_predicate_excludes_every_spelling_of_the_mode():
    """Run against real SQLite, not eyeballed.

    `'Venue_Books'` is the case that matters: `normalize` lower-cases
    before comparing, so Python already calls that venue hand-booked. A
    predicate that did not would blast exactly the venue the UI had
    stopped offering blasts to, and nothing on either side would say so.
    """
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE venues (id INTEGER PRIMARY KEY, booking_mode TEXT)")
    c.executemany("INSERT INTO venues (id, booking_mode) VALUES (?, ?)",
                  [(1, "venue_books"), (2, "artist_books"), (3, None),
                   (4, "Venue_Books"), (5, "  venue_books  "), (6, ""),
                   (7, "nonsense")])
    kept = [r[0] for r in c.execute(
        "SELECT id FROM venues WHERE " + bm.not_venue_books_sql("venues"))]
    assert kept == [2, 3, 6, 7], (
        "the blast predicate disagrees with booking_mode.normalize about "
        f"who is hand-booked: kept {kept}")

    flagged = [r[0] for r in c.execute(
        "SELECT id FROM venues WHERE "
        + bm.venue_books_sql("venues") + " = 1")]
    assert flagged == [1, 4, 5], f"venue_books_sql disagrees: {flagged}"

    # ...and the two are exact complements. Written as its own assertion
    # because a payload flag and a sweep filter drifting apart is how a
    # venue would see "blasts are off for you" above settings that were
    # still firing.
    assert sorted(kept + flagged) == [1, 2, 3, 4, 5, 6, 7]


def test_normalize_and_the_sql_agree_row_for_row():
    """Pinned against each other rather than each against a fixture,
    which is the only version of this test that catches a change to one
    of them."""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE venues (id INTEGER PRIMARY KEY, booking_mode TEXT)")
    vals = ["venue_books", "artist_books", None, "Venue_Books", " VENUE_BOOKS",
            "", "venue books", "venue_bookss", "hold"]
    c.executemany("INSERT INTO venues (id, booking_mode) VALUES (?, ?)",
                  list(enumerate(vals, start=1)))
    sql = {r[0]: bool(r[1]) for r in c.execute(
        "SELECT id, " + bm.venue_books_sql("venues") + " FROM venues")}
    for i, v in enumerate(vals, start=1):
        py = (bm.normalize(v) == bm.VENUE_BOOKS)
        assert sql[i] is py, (
            f"{v!r}: SQL says venue_books={sql[i]}, normalize says {py}")


# ── 2. the sweeps carry it ────────────────────────────────────────────

def test_the_three_automatic_senders_are_all_gated():
    """Source-level, and deliberately so: these are hourly sweeps over
    every venue on the platform, and the behavioral test for one of them
    would need a scheduler run. The behavior of the predicate they use is
    pinned above; this pins that they use it.

    Comments stripped first. Every one of these functions now carries a
    comment explaining the gate, and a grep that its own explanation
    satisfies is the mistake this repo has made nine times.
    """
    sched = _code_only((ROOT / "backend" / "scheduler.py").read_text())
    assert sched.count("_bm_not_vb(") == 2, (
        "the two scheduler sweeps that mail artists about open gigs must "
        "both carry the gate: process_open_gig_notifications (which also "
        "feeds the daily digest) and process_radius_blast. Found "
        f"{sched.count('_bm_not_vb(')}")

    gigs = _code_only((ROOT / "backend" / "routes" / "gigs.py").read_text())
    assert "_booking_mode.venue_books(db, venue_id)" in gigs, (
        "fire_cancelled_gig_blast no longer checks the mode -- a "
        "cancellation at a hand-booking venue would blast every "
        "preferred artist in range an invitation to book it")

    rem = _code_only((ROOT / "backend" / "routes" / "gig_reminders.py").read_text())
    assert "_bm_remind.venue_books(db, venue_id)" in rem, (
        "POST .../remind is the venue firing a blast by hand; hiding the "
        "button is not a gate")


def test_the_gate_is_before_the_waitlist_fallback():
    """Order, not just presence.

    `_has_active_waitlist` excludes availability rows on purpose, so a
    cancellation at a `venue_books` venue falls straight PAST the
    "notify the waitlist instead" branch and into the blast. Putting the
    mode check after it would have left that path open -- and that is
    the path a cancellation actually takes.
    """
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    start = src.index("def fire_cancelled_gig_blast")
    body = src[start:start + 6000]
    i_mode = body.index("_booking_mode.venue_books(db, venue_id)")
    i_wl = body.index("_has_active_waitlist(db, gig_id)")
    assert i_mode < i_wl, (
        "the booking_mode gate must come before the waitlist fallback")


# ── 3. the payload the pages branch on ────────────────────────────────

@pytest.fixture(scope="module")
def real_schema_venue():
    """Production's own `setup_database()`, in a subprocess.

    Same shape as `test_booking_mode.py` and
    `test_availability_is_visible.py`: `conftest.py`'s hand-maintained
    schema carries neither `venues.booking_mode` nor
    `gig_waitlist.picked_at` / `finalized_at`, which is all this file is
    about.
    """
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmp = tempfile.mkdtemp(prefix="gigsfill-noblast-")
    path = os.path.join(tmp, "nb.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (8600, 'Hand', 'Booker', 'hand@nb.test', 'h')"""))
    db.commit()
    yield db
    db.close()
    engine.dispose()


@pytest.fixture
def two_venues(real_schema_venue):
    """One hand-booking venue and one normal one, each with a published
    future date, plus one act available at the first.

    Both venues on every test, so each assertion can fail by
    over-reporting as well as under-reporting -- the mode flag is only
    useful if it is actually different between the two.

    +12 days so no timezone offset can move the date across today;
    CLAUDE.md records three tests that passed at noon and failed after
    5pm Pacific for exactly that reason.
    """
    db = real_schema_venue
    for t in ("gig_waitlist", "gig_slots", "gigs", "notifications"):
        db.execute(text(f"DELETE FROM {t} WHERE 1=1"))
    db.execute(text("DELETE FROM artists WHERE id BETWEEN 8620 AND 8629"))
    db.execute(text("DELETE FROM venues WHERE id IN (8601, 8602)"))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, booking_mode)
        VALUES (8601, 8600, 'Hand Room', 'Nashville', 'TN', 'venue_books'),
               (8602, 8600, 'Normal Room', 'Nashville', 'TN', 'artist_books')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles, repertoire)
        VALUES (8620, 8600, 'Free Friday', 'Nashville', 'TN', 'Live Band',
                'Trio', 'Rock', 'Covers'),
               (8621, 8600, 'Other Act', 'Nashville', 'TN', 'Live Band',
                'Trio', 'Rock', 'Covers')"""))
    when = (_dt.date.today() + _dt.timedelta(days=12)).isoformat()
    for gid, vid in ((9100, 8601), (9101, 8602)):
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (:g, :v, :d, '19:00', '23:00', 200, 'open', 0,
                    'Live Band', 0)"""), {"g": gid, "v": vid, "d": when})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type)
            VALUES (:s, :g, 1, '19:00', '23:00', 200, 'open', 'Live Band')"""),
            {"s": gid * 10, "g": gid})
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9100, 8620, 'availability')"""))
    # The owning window for a date 12 days out is `open_gig_2w`, whose
    # cancel_notify_* DEFAULTS are both 0 -- so without this row
    # `fire_cancelled_gig_blast` returns long before it does anything, and
    # the behavioral test below would pass with the gate removed. A
    # vacuously-passing test is the same mistake as the bug it is for,
    # inverted (CLAUDE.md on the three clocks says so in as many words).
    db.execute(text("DELETE FROM venue_email_notifications "
                    " WHERE venue_id IN (8601, 8602)"))
    for vid in (8601, 8602):
        db.execute(text("""
            INSERT INTO venue_email_notifications
                   (venue_id, notification_key, enabled,
                    cancel_notify_preferred, waive_frequency)
            VALUES (:v, 'open_gig_2w', 1, 1, 1)"""), {"v": vid})
    db.execute(text(
        "UPDATE gigs SET radius_blast_token = NULL, frequency_exempt = 0"))
    db.commit()
    db.gig_date = when
    return db


def test_the_venue_calendar_is_told_the_mode_on_every_gig(two_venues):
    """`GigReminder.sync(gig)` and the blast banner both decide from the
    gig object they are handed, before anything else has loaded. A
    page-level fetch would race the first bubble click -- and the failure
    would be the button flashing up on exactly the venue that reported
    it.
    """
    from backend.routes.gigs import list_venue_gigs
    hand = list_venue_gigs(8601, user=_user(8600), db=two_venues)
    normal = list_venue_gigs(8602, user=_user(8600), db=two_venues)
    assert hand and normal
    assert all(g["venue_books"] == 1 for g in hand), (
        "the hand-booking venue's gigs do not carry venue_books, so the "
        "Remind button and the Next Blast banner both render")
    assert all(g["venue_books"] == 0 for g in normal), (
        "a normal venue is being told it is hand-booked -- it would "
        "silently lose its blast banner and its Remind button")


def test_the_artist_calendar_is_told_the_mode_on_every_gig(two_venues):
    """The bulk "mark my available dates" list is built from these rows
    and has to know which venues take availability instead of bookings.
    Without the flag it would offer every venue on the calendar."""
    from starlette.requests import Request

    from backend.routes.gigs import list_gigs
    req = Request({"type": "http", "method": "GET", "path": "/gigs",
                   "headers": [], "query_string": b"",
                   "client": ("127.0.0.1", 0)})
    rows = list_gigs(req, user=_user(8600), db=two_venues)
    by_gig = {r["id"]: r for r in rows}
    assert 9100 in by_gig and 9101 in by_gig, "the fixture gigs are not visible"
    assert by_gig[9100]["venue_books"] == 1
    assert by_gig[9101]["venue_books"] == 0


def test_the_cancellation_blast_returns_before_it_sends(two_venues, monkeypatch):
    """Behavioral, because the ~196-email loop this feature already caused
    once came from a GATE that did not filter rather than a sender that
    did.

    Asserted on `gigs.radius_blast_token`, not on "no mail left". The
    token is stamped BEFORE the cooldown check and before SMTP is even
    read -- *"so calendar updates immediately"* -- so it is the first
    observable thing a blast does, and the one side effect that cannot be
    satisfied by this environment simply having no mail transport. (It is
    also what paints the gig "blasted -- first to book" on every artist
    calendar in range, which is the lie in miniature.)

    The control case is the venue next door: the same call on the
    `artist_books` gig MUST stamp one, or this test would pass against a
    function that no longer blasts for anybody.
    """
    from backend.routes import gigs as G
    seen = []
    monkeypatch.setattr(G, "_has_active_waitlist",
                        lambda *a, **k: seen.append("waitlist") or False,
                        raising=False)

    G.fire_cancelled_gig_blast(two_venues, 9100, 8601)
    tok = two_venues.execute(text(
        "SELECT radius_blast_token FROM gigs WHERE id = 9100")).scalar()
    assert tok is None, (
        "the hand-booking venue's cancellation blasted: every preferred "
        "artist in range invited to book a date the platform refuses them")
    assert not seen, (
        "the mode gate ran AFTER the waitlist check -- which is the branch "
        "a cancellation at one of these venues actually falls through, "
        "because _has_active_waitlist excludes availability rows")

    G.fire_cancelled_gig_blast(two_venues, 9101, 8602)
    ctl = two_venues.execute(text(
        "SELECT radius_blast_token FROM gigs WHERE id = 9101")).scalar()
    assert ctl, (
        "the control gig did not blast either, so the assertion above "
        "proves nothing about the mode")


def test_the_manual_reminder_is_refused_with_a_reason(two_venues):
    """A 400 that says what to do instead. A bare refusal on a button the
    venue can still see (an older cached page, or a second team member's
    tab) reads as the platform being broken."""
    import asyncio

    from fastapi import HTTPException
    from starlette.requests import Request

    from backend.routes.gig_reminders import RemindBody, send_reminder

    req = Request({"type": "http", "method": "POST", "path": "/x",
                   "headers": [], "query_string": b"",
                   "client": ("127.0.0.1", 0)})

    class _BG:
        def add_task(self, *a, **k):
            raise AssertionError("queued a send at a hand-booking venue")

    with pytest.raises(HTTPException) as e:
        asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
            send_reminder(8601, 9100, RemindBody(preferred=True, radius=False),
                          req, _BG(), user=_user(8600), db=two_venues))
    assert e.value.status_code == 400
    assert "available" in str(e.value.detail).lower(), (
        "the refusal must name the thing the venue should do instead")


# ── 4. the artist's way back out ──────────────────────────────────────

def test_withdrawing_removes_the_row(two_venues):
    from backend.routes.waitlist import withdraw_availability
    out = withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    assert out["status"] == "withdrawn"
    assert out["was_picked"] is False
    left = two_venues.execute(text(
        "SELECT COUNT(*) FROM gig_waitlist WHERE gig_id=9100 AND artist_id=8620"
    )).scalar()
    assert left == 0, "the availability row survived the withdrawal"


def test_withdrawing_twice_is_not_an_error(two_venues):
    """The button is drawn from a payload that can be seconds stale, and
    "you were not available anyway" is not something the artist can act
    on. A 404 here would surface as a red error modal on a successful
    action."""
    from backend.routes.waitlist import withdraw_availability
    withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    again = withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    assert again["status"] == "not_declared"


def test_withdrawing_leaves_the_other_acts_answer_alone(two_venues):
    """The DELETE is keyed on (gig, artist, source). An over-broad one
    would quietly clear the venue's whole list for that night, and the
    venue would see it as nobody having answered."""
    from backend.routes.waitlist import withdraw_availability
    two_venues.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9100, 8621, 'availability')"""))
    two_venues.commit()
    withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    rest = two_venues.execute(text(
        "SELECT artist_id FROM gig_waitlist WHERE gig_id=9100")).fetchall()
    assert [r[0] for r in rest] == [8621]


def test_a_cancellation_queue_row_is_not_an_availability(two_venues):
    """Scoped to `source='availability'`.

    `gig_waitlist` is UNIQUE(gig_id, artist_id), so one artist holds at
    most one row per gig -- but the same artist can be on the
    CANCELLATION queue for a different gig, and an endpoint that matched
    on (gig, artist) alone would take them off a real waitlist, position
    and all, from a button labelled Un-Available.
    """
    from backend.routes.waitlist import withdraw_availability
    two_venues.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9101, 8620, 'cancellation')"""))
    two_venues.commit()
    out = withdraw_availability(9101, 8620, user=_user(8600), db=two_venues)
    assert out["status"] == "not_declared"
    still = two_venues.execute(text(
        "SELECT source FROM gig_waitlist WHERE gig_id=9101 AND artist_id=8620"
    )).scalar()
    assert still == "cancellation", "took the act off a real waitlist"


def test_a_finalized_date_refuses_and_says_why(two_venues):
    """By then it is a booking, with a contract and possibly a charge
    behind it. Deleting half of one from this endpoint is the failure
    mode worth a 409."""
    from fastapi import HTTPException

    from backend.routes.waitlist import withdraw_availability
    two_venues.execute(text("""
        UPDATE gig_waitlist SET source='hold',
               finalized_at=CURRENT_TIMESTAMP
         WHERE gig_id=9100 AND artist_id=8620"""))
    two_venues.commit()
    with pytest.raises(HTTPException) as e:
        withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    assert e.value.status_code == 409
    assert "cancel" in str(e.value.detail).lower(), (
        "the refusal has to point at the action that does work")
    still = two_venues.execute(text(
        "SELECT COUNT(*) FROM gig_waitlist WHERE gig_id=9100 AND artist_id=8620"
    )).scalar()
    assert still == 1, "a finalized row was deleted anyway"


def test_withdrawing_after_being_picked_tells_the_venue(two_venues):
    """The one case the venue hears about.

    A pick is silent to the artist (Phase 1: nothing reaches the act
    until `finalize`), so they cannot be held to it -- but the venue HAS
    built a night around them, and `finalize` would otherwise be the
    moment it found out. In-app, not an email: the owner's standing rule
    is that every email is a template, and this is not a promise that
    the date is in trouble.
    """
    from backend.routes.waitlist import withdraw_availability
    two_venues.execute(text(
        "UPDATE gig_waitlist SET picked_at=CURRENT_TIMESTAMP "
        "WHERE gig_id=9100 AND artist_id=8620"))
    two_venues.commit()
    out = withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    assert out["was_picked"] is True
    rows = two_venues.execute(text(
        "SELECT user_id, notification_type, message FROM notifications "
        " WHERE gig_id = 9100")).mappings().all()
    assert rows, "the venue was never told its pick had gone"
    assert rows[0]["user_id"] == 8600
    assert "Free Friday" in rows[0]["message"], (
        "the notification has to name the act, or the venue cannot act on it")


def test_an_unpicked_withdrawal_is_nobodys_news(two_venues):
    """The other direction. A message per change of mind turns the
    venue's list into noise, and the venue has not acted on an unpicked
    answer."""
    from backend.routes.waitlist import withdraw_availability
    withdraw_availability(9100, 8620, user=_user(8600), db=two_venues)
    n = two_venues.execute(text(
        "SELECT COUNT(*) FROM notifications WHERE gig_id = 9100")).scalar()
    assert n == 0


def test_another_users_act_cannot_be_withdrawn(two_venues):
    from fastapi import HTTPException

    from backend.routes.waitlist import withdraw_availability
    two_venues.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (8699, 'Someone', 'Else', 'else@nb.test', 'h')"""))
    two_venues.commit()
    with pytest.raises(HTTPException) as e:
        withdraw_availability(9100, 8620, user=_user(8699), db=two_venues)
    assert e.value.status_code in (403, 404)
    two_venues.execute(text("DELETE FROM users WHERE id = 8699"))
    two_venues.commit()


def test_the_availability_list_carries_the_city(two_venues):
    """The artist's own "All Booked Gigs" table has a City / State column,
    and an availability row rendered beside bookings with it blank looks
    like missing data rather than a different kind of row."""
    from backend.routes.waitlist import get_artist_availability
    out = get_artist_availability(8620, user=_user(8600), db=two_venues)
    assert out["items"], "the act's own answer is missing from its list"
    assert out["items"][0]["city"] == "Nashville"
    assert out["items"][0]["state"] == "TN"


# ── 5. the surfaces ───────────────────────────────────────────────────

def test_an_answered_night_is_never_a_dead_end():
    """What this test has always been for, through two relabellings.

    2026-11-21, the owner: *"instead of blackening out the I'm Available
    button, turn it into a RED 'Mark as Un-Available Now'."* A disabled
    button stated the state and dead-ended -- an act whose Friday fills up
    had no way back except asking the venue.

    2026-12-02 he collapsed the two controls: *"Un-Available and 'Can't
    Play' are the same thing."* So the footer now shows only the answer
    NOT given, and the way back out of a yes is the "Can't Play" button
    rather than a withdraw button. The invariant is unchanged and is what
    is asserted: an act that has answered is always offered the other
    answer. The LABEL is pinned in `test_gig_modal_buttons.py`, which is
    where the owner's wording decisions live.
    """
    js = _js_code_lines((ROOT / "app/static/js/gig-modal.js").read_text())
    assert "_cantPlay" in js, "no way back out of an availability"
    assert "return _cantPlay;" in js, (
        "an act that said yes is not offered the other answer")
    assert "window._gmCantPlay = async function" in js
    assert js.count("window._gmCantPlay = async function") == 1, (
        "one handler, or the two screens that call it will drift")
    # The withdraw door still EXISTS -- the booked-gigs table and the bulk
    # list both call it -- it is only the footer button that is retired.
    assert js.count("_gmUnmarkAvailable = async function") == 1, (
        "the withdrawal handler went with the button; its other callers "
        "would break silently")
    # The old dead end, gone.
    assert "You said you're available" not in js, (
        "the disabled button is still there -- which of the two renders is "
        "then a question of which branch ran")


def test_withdrawing_is_offered_even_when_every_slot_is_taken():
    """The guard that used to sit at the top of `_availabilityBtn`.

    `if (!openBookable.length) return ''` meant a venue that filled the
    night with other acts left this artist still on its availability
    list, still told "you responded you can play" by the banner, and
    with no button at all -- the one state where getting out matters
    most.

    PINNED AS AN INVARIANT, not as a literal. This test quoted the whole
    line and broke on 2026-12-02 when the guard gained a second clause
    (`&& !data.venue_books`, so a hand-booking venue takes availability on
    a full night too) -- correct code, red test, the shape
    `test_review_gate.py` had when it pinned `date('now')`. What has to
    hold is narrower and does not change: `already` comes FIRST, so no
    arrangement of the rest can suppress the way out.

    The behavioral half is `tests/js/a_booked_night_still_takes_availability.js`,
    which renders the real footer in both states.
    """
    js = (ROOT / "app/static/js/gig-modal.js").read_text()
    start = js.index("function _availabilityBtn")
    body = js[start:js.index("\n}", start)]
    code = _js_code_lines(body)
    m = re.search(r"if \(([^)]*)\) return '';", code)
    assert m, "the no-open-slots guard is gone entirely"
    assert m.group(1).strip().startswith("!already"), (
        "the guard no longer leads with !already, so an act that has "
        "answered can lose its way out: " + m.group(1))
    assert "openBookable.length" in m.group(1), m.group(1)


def test_the_hover_card_says_it_too():
    """The owner: *"'You responded you can play'... Let's add this to the
    top of the Hover modal that comes up too."*

    `gig-hover-card.js` is shared by seven pages and knows none of them,
    so the banner arrives on the gig-shaped object rather than the module
    reaching for a page global.
    """
    card = _js_code_lines((ROOT / "app/static/js/gig-hover-card.js").read_text())
    assert "bannerHtml: g.bannerHtml" in card, (
        "payloadFromGig drops the banner, so only the pre-flattened "
        "showcase payload can ever show one")
    abg = _js_code_lines((ROOT / "app/static/js/artist.book-gigs.js").read_text())
    assert "You responded you can play" in abg
    assert "_declaredHere = (gigClass === 'available-mine')" in abg, (
        "read off the already-computed class; `isMyGig` is local to "
        "getGigClass and referencing it here kills the whole render loop")
    assert "Object.assign({}, g, { bannerHtml:" in abg, (
        "`g` is a row of the array the whole page renders from -- a key "
        "added to it travels into the gig modal and the filters")


def test_the_booked_gigs_list_can_include_available_dates():
    """The owner: *"let's add a button at the top 'Show Gigs Marked
    Available to Play'... so the Artist can easily see all of the dates
    in a list that shows all booked gigs AND, if the button is clicked at
    the top, includes the marked available gigs."*
    """
    js = _js_code_lines(
        (ROOT / "app/static/js/artist-booked-gigs-modal.js").read_text())
    assert "Show Gigs Marked Available to Play" in js
    assert "_artistBookedGigsToggleAvail" in js
    assert "availRows" in js and "visibleRows" in js


def test_the_exports_stay_bookings_only():
    """`gigsfill_booked_gigs.csv` goes to an accountant or a venue. A
    night the artist merely offered to play is not a booking, so the
    availability rows live in their own array and the exports read
    `STATE.rows`."""
    src = (ROOT / "app/static/js/artist-booked-gigs-modal.js").read_text()
    for fn in ("function exportCsv", "function exportPdf"):
        start = src.index(fn)
        body = _js_code_lines(src[start:start + 3000])
        assert "visibleRows" not in body, (
            f"{fn} exports the availability rows as bookings")
        assert "STATE.rows" in body


def test_the_bulk_list_does_not_re_derive_eligibility():
    """2026-11-21, the owner: *"Bulk availability, i like that idea, like
    a simple list showing the dates from a particular venue, line by
    line, with the I'm Available button, or the button to turn it off
    again."*

    It reuses `_abgGigClass` -- the function that paints the calendar
    bubbles -- rather than deciding again which dates this act may mark.
    A second copy of that rule is how the bulk screen and the calendar
    behind it would start disagreeing about one night, with the artist
    unable to tell which was lying. The repo's own history: a local copy
    of an access gate was *"correct exactly until the real one is
    tightened"*.
    """
    p = ROOT / "app/static/js/artist-availability-bulk.js"
    assert p.exists(), "the bulk-availability module is missing"
    js = _js_code_lines(p.read_text())
    assert "window._abgGigClass" in js, "re-deciding eligibility locally"
    # The two actions delegate as well, for the same reason: the
    # conflict dialog, the confirmation copy and the "a finalized date
    # is a booking now" refusal all live in one place.
    assert "window._gmMarkAvailable" in js
    assert "window._gmUnmarkAvailable" in js
    assert "fetch(" not in js, (
        "the bulk list should need no endpoint of its own -- it reads the "
        "rows the calendar already has")
    abg = _js_code_lines((ROOT / "app/static/js/artist.book-gigs.js").read_text())
    assert "_abgAllGigs" in abg, "the unfiltered gig list is not exposed"
    assert "window._abgGigClass = getGigClass" in abg


def test_the_bulk_list_reads_the_unfiltered_gigs():
    """`_abgGigs` is the SEARCH-FILTERED copy. An artist who had typed a
    city into the calendar filter would have got a bulk list missing the
    dates they came to mark, with nothing on screen saying why."""
    js = _js_code_lines((ROOT / "app/static/js/artist-availability-bulk.js").read_text())
    assert "window._abgAllGigs" in js
    assert "window._abgGigs" not in js


def test_neither_mark_path_stacks_a_second_modal():
    """Both handlers re-open the gig modal on success, which is right
    when the gesture started there and wrong from either list screen.
    Asked of the DOM rather than passed in, so a third call site cannot
    forget to say which it is."""
    gm = _js_code_lines((ROOT / "app/static/js/gig-modal.js").read_text())
    assert "_cameFromGigModal" in gm
    abg = _js_code_lines((ROOT / "app/static/js/artist.book-gigs.js").read_text())
    assert "_ovJW" in abg and "openGigFromDayModal" in abg


def test_the_venue_gig_modal_drops_the_blast_furniture():
    """The owner's actual report: the Remind button and the Next Blast
    banner, on a published date at a hand-booking venue."""
    rem = _js_code_lines((ROOT / "app/static/js/gig-reminder.js").read_text())
    assert "Number(gig.venue_books) === 1" in rem, (
        "the Remind Artists button still renders at a hand-booking venue")
    vcg = _js_code_lines((ROOT / "app/static/js/venue.create-gigs.js").read_text())
    assert "Number(gig.venue_books) === 1" in vcg, (
        "the Next Blast banner still promises an email that no longer fires")


def test_the_settings_pane_follows_the_toggle():
    """The owner: *"The preferences in Settings should also be hidden if
    the venue user chooses this option... so, let's put this all behind
    this setting also, so everything is neat and clean."*

    AND WITH NOTHING IN ITS PLACE since 2026-12-07. There was a teal
    panel explaining that blasts were off and naming the toggle that
    would bring them back; the owner removed it -- *"no need to tell a
    user about settings they dont need"* -- which reverses the reasoning
    it was added with ("a pane that simply loses a block leaves the venue
    hunting for a toggle they remember").

    An owner decision reversing an owner decision, so this is repointed
    rather than worked around, and the ABSENCE is asserted: a test still
    demanding the note would pin the reversed decision, which is the
    `test_review_gate.py` mistake. What makes the removal safe is that
    the governing toggle is a few lines up in the same pane, visible and
    labelled -- nothing is unexplained, and turning it off brings the
    section straight back.
    """
    html = (ROOT / "app/venue-create-gigs.html").read_text()
    for el in ('id="venueOpenGigBlastSection"', 'id="venueSameDayApprovalRow"'):
        assert el in html, f"{el} is missing from the Settings pane"
    assert 'id="venueOpenGigBlastOff"' not in html, (
        "the replacement note is back; the owner removed it deliberately")
    assert "I book my own line-up" in html, (
        "the toggle that governs the section is gone from the pane, which "
        "is what made removing the explanation safe")
    js = _js_code_lines(
        (ROOT / "app/static/js/venue-create-gigs-init.js").read_text())
    assert "_applyBookingModeToSettings" in js
    assert js.count("_applyBookingModeToSettings(") == 2, (
        "called from exactly one place -- inside _revealLineupTab -- so the "
        "pane and the Line-up tab cannot disagree about the mode")
    # ...and _revealLineupTab is itself wired to all three moments.
    assert js.count("_revealLineupTab(") == 4, (
        "page load, the Settings load and the toggle's own save, plus the "
        "definition")


def test_the_gig_modal_got_wider_without_moving_every_other_modal():
    """The owner: *"the Styles lines are on two lines now, they were on
    one before, so let's widen this modal a little."*

    Page-scoped. `.modal` in gigsfill-modern.css is every modal on every
    page, including confirmation dialogs that are correctly narrow.
    """
    html = (ROOT / "app/venue-create-gigs.html").read_text()
    assert "#gigModal .modal.modal-clean {\n    max-width: 880px;" in html
    css = (ROOT / "app/static/css/gigsfill-modern.css").read_text()
    assert "max-width: 720px;" in css, (
        "the shared modal width was changed instead of overridden")
    # The phone clamp must still win: equal specificity, so source order.
    i_wide = html.index("max-width: 880px")
    i_clamp = html.index("max-width: calc(100vw - 16px)")
    assert i_wide < i_clamp, (
        "the 880px rule sits after the phone clamp and overrides it, so the "
        "modal is 880px wide on a 390px screen")


def test_a_venue_name_with_an_apostrophe_does_not_kill_the_button():
    """`tests/js/onclick_venue_name_escaping.js` loads the real `jsAttr`
    out of `security.js` and round-trips a venue name the way a browser
    does: the attribute's HTML entities are decoded BEFORE the JS inside
    it is parsed.

    All three availability handlers added today passed the venue name
    through the plain HTML escaper, which turns `'` into `&#39;` --
    decoded back to a bare apostrophe that closes the single-quoted JS
    string. "Joe's Bar" gave a SyntaxError and a button that silently did
    nothing, on the one screen whose whole job is a list of venues.
    `security.js` calls this *"the recurring XSS sink across the
    codebase"* and has carried the fix since May 2026, so three LOCAL
    copies of the escaper (the first version of this fix) were the other
    mistake CLAUDE.md warns about.

    The JS file also asserts that the BARE escaper still fails the same
    round trip, so it cannot quietly stop distinguishing the two.
    """
    import subprocess
    r = subprocess.run(["node", "tests/js/onclick_venue_name_escaping.js"],
                       cwd=str(ROOT), capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK:" in r.stdout


def test_the_escaper_is_the_shared_one():
    """No local re-implementation. A copy of this rule is correct exactly
    until `security.js` tightens it -- which is how `flyers.py` ended up
    with 13 access gates missing `deleted_at IS NULL`."""
    for rel in ("app/static/js/gig-modal.js",
                "app/static/js/artist-availability-bulk.js",
                "app/static/js/artist-booked-gigs-modal.js"):
        js = _js_code_lines((ROOT / rel).read_text())
        assert "escJsAttr" not in js, (
            f"{rel} carries its own copy of security.js's jsAttr")
        assert "jsAttr(" in js, f"{rel} does not use the shared helper"


def test_every_touched_script_moved_its_cache_buster():
    """CLAUDE.md's rule, and this project's most repeated deploy mistake:
    a JS fix is not live until every page's `?v=` moves. Checked per
    PAGE, because gig-modal.js and gig-hover-card.js are loaded by more
    than one and a half-bumped pair is the hard version of this bug.
    """
    import re as _re
    expected = {
        "artist.book-gigs.js": 204,
        "gig-modal.js": 61,
        "gig-hover-card.js": 27,
        "artist-booked-gigs-modal.js": 6,
        "artist-book-gigs-init.js": 24,
        "gig-reminder.js": 22,
        "venue.create-gigs.js": 307,
        "venue-create-gigs-init.js": 24,
        "artist-availability-bulk.js": 1,
    }
    pages = list(ROOT.glob("app/*.html"))
    seen = {}
    for p in pages:
        src = p.read_text()
        for name, want in expected.items():
            for m in _re.finditer(_re.escape(name) + r"\?v=(\d+)", src):
                seen.setdefault(name, set()).add(int(m.group(1)))
                assert int(m.group(1)) >= want, (
                    f"{p.name} still loads {name}?v={m.group(1)}, "
                    f"expected at least {want}")
    assert "artist-availability-bulk.js" in seen, (
        "the new module is not loaded by any page")
    for name, vs in seen.items():
        assert len(vs) == 1, (
            f"{name} is loaded at {sorted(vs)} across pages -- one page is "
            "serving the old file")
