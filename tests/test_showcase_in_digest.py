"""A showcase in the 4-week digest says SHOWCASE, and carries the count.

2026-11-11, from the owner's own digest:

    Wed, Dec 02, 2026 · TBD - Thousand Oaks, CA
    Slot 1 · 7:00 PM – 10:00 PM · Fridays Past · BOOKED

Both of those nights were showcases with no venue and no booking. The
digest fetched them as external gigs and hard-coded every external gig's
slot status to 'booked', so the one email that tells an artist what their
next four weeks look like called an unbooked ask "BOOKED" — and left out
the number the showcase exists to produce.

The rules:
  1. A showcase says SHOWCASE, not BOOKED.
  2. Once a room is locked in it says so, because that is a different
     fact and the artist acts differently on it.
  3. The tally is counted the way the app counts it -- YES and MAYBE by
     heads, NO by replies. Two places showing the same three numbers
     differently is worse than showing them nowhere.
  4. An ordinary external gig the artist logged themselves is still
     BOOKED. This changes showcases only.
"""
import importlib
import os
import sqlite3
import tempfile
import uuid
from pathlib import Path

import pytest

import backend.services.open_gig_digest as D


@pytest.fixture(scope="module")
def dbfile():
    """The real schema in a throwaway file. GIGSFILL_DB_PATH is restored
    and backend.db reloaded before any test runs, so nothing here can
    write to the project database."""
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-dig-{uuid.uuid4().hex[:8]}.db"
    previous = os.environ.get("GIGSFILL_DB_PATH")
    try:
        os.environ["GIGSFILL_DB_PATH"] = str(path)
        importlib.reload(bdb)
        bdb.setup_database()
    finally:
        if previous is None:
            os.environ.pop("GIGSFILL_DB_PATH", None)
        else:
            os.environ["GIGSFILL_DB_PATH"] = previous
        importlib.reload(bdb)

    yield path
    try:
        path.unlink()
    except OSError:
        pass


@pytest.fixture
def cur(dbfile):
    conn = sqlite3.connect(str(dbfile))
    yield conn.cursor()
    conn.commit()
    conn.close()


def mk_artist(cur, name="Fridays Past"):
    cur.execute("INSERT INTO users (first_name, email, password) VALUES (?, ?, 'x')",
                (name, f"{uuid.uuid4().hex[:8]}@example.com"))
    uid = cur.lastrowid
    cur.execute("INSERT INTO artists (user_id, name, city, state) "
                "VALUES (?, ?, 'Thousand Oaks', 'CA')", (uid, name))
    return cur.lastrowid


def mk_external(cur, artist_id, days_out=7, venue="TBD"):
    cur.execute(
        "INSERT INTO artist_external_gigs (artist_id, venue_name, venue_city, "
        "venue_state, date, start_time, end_time) "
        "VALUES (?, ?, 'Thousand Oaks', 'CA', date('now', ?), '19:00', '22:00')",
        (artist_id, venue, f"+{int(days_out)} days"))
    return cur.lastrowid


def mk_showcase(cur, artist_id, ext_id, status="gathering"):
    cur.execute(
        "INSERT INTO artist_showcases (artist_id, slug, title, city, state, "
        "external_gig_id, status) VALUES (?, ?, 'Fridays Past in Thousand Oaks', "
        "'Thousand Oaks', 'CA', ?, ?)",
        (artist_id, uuid.uuid4().hex[:10], ext_id, status))
    return cur.lastrowid


def rsvp(cur, showcase_id, answer, party=1):
    cur.execute(
        "INSERT INTO showcase_rsvps (showcase_id, email, answer, party_size) "
        "VALUES (?, ?, ?, ?)",
        (showcase_id, f"{uuid.uuid4().hex[:8]}@example.com", answer, party))


def rows_for(cur, artist_id):
    return D._fetch_artist_external_gigs_for_digest(cur, artist_id, window_days=28)


def render(rows):
    for r in rows:
        r.setdefault("_owner_artist_name", "Fridays Past")
    _subj, body = D._render_digest_email_live(
        salutation="Fridays Past", rows=[], booked_rows=rows,
        multi_artist_user=True)
    return body


# ── what the slot says ────────────────────────────────────────────────────

def test_a_showcase_is_not_booked(cur):
    a = mk_artist(cur)
    e = mk_external(cur, a)
    mk_showcase(cur, a, e)
    row = rows_for(cur, a)[0]
    assert row["slots"][0]["status"] == "showcase"
    html = render([row])
    assert "Showcase" in html
    assert ">Booked<" not in html


def test_a_plain_external_gig_is_still_booked(cur):
    """The artist logged a real gig of their own. That IS a commitment."""
    a = mk_artist(cur)
    mk_external(cur, a, venue="The Canyon")
    row = rows_for(cur, a)[0]
    assert row["slots"][0]["status"] == "booked"
    assert row["_showcase"] is None
    assert ">Booked<" in render([row])


def test_a_confirmed_showcase_says_so(cur):
    """A room is locked in: a different fact, and the artist acts on it
    differently."""
    a = mk_artist(cur)
    e = mk_external(cur, a)
    mk_showcase(cur, a, e, status="confirmed")
    row = rows_for(cur, a)[0]
    assert row["slots"][0]["status"] == "showcase_confirmed"
    assert "Confirmed" in render([row])


def test_a_cancelled_showcase_leaves_the_gig_alone(cur):
    a = mk_artist(cur)
    e = mk_external(cur, a)
    mk_showcase(cur, a, e, status="cancelled")
    row = rows_for(cur, a)[0]
    assert row["slots"][0]["status"] == "booked"
    assert row["_showcase"] is None


# ── the numbers ───────────────────────────────────────────────────────────

def test_yes_counts_heads_and_no_counts_replies(cur):
    """The same rule as counts() in showcase-actions.js. Somebody
    answering "yes, three of us" is three people coming; somebody saying
    no is one person not coming, whoever they might have brought."""
    a = mk_artist(cur)
    e = mk_external(cur, a)
    sc = mk_showcase(cur, a, e)
    rsvp(cur, sc, "yes", 3)
    rsvp(cur, sc, "yes", 1)
    rsvp(cur, sc, "maybe", 2)
    rsvp(cur, sc, "no", 4)
    t = rows_for(cur, a)[0]["_showcase"]
    assert t["yes"] == 4          # 3 + 1 heads
    assert t["maybe"] == 2
    assert t["no"] == 1           # one reply, not four heads
    assert t["replies"] == 4


def test_the_numbers_reach_the_email(cur):
    a = mk_artist(cur)
    e = mk_external(cur, a)
    sc = mk_showcase(cur, a, e)
    for _ in range(9):
        rsvp(cur, sc, "yes", 2)
    rsvp(cur, sc, "maybe", 1)
    html = render(rows_for(cur, a))
    assert ">18</b> <span style='color:#6b7280;'>yes<" in html
    assert ">1</b> <span style='color:#6b7280;'>maybe<" in html
    assert ">0</b> <span style='color:#6b7280;'>no<" in html


def test_a_showcase_nobody_has_answered_yet_shows_no_tally(cur):
    """A row of zeroes in the artist's inbox is a reminder they have not
    sent the email, which the page already tells them. The badge still
    says SHOWCASE."""
    a = mk_artist(cur)
    e = mk_external(cur, a)
    mk_showcase(cur, a, e)
    html = render(rows_for(cur, a))
    assert "Showcase" in html
    assert "yes</span>" not in html


def test_the_js_counts_the_same_way(cur):
    """Two places show these three numbers. If they ever disagree, one of
    them is lying to the artist about how many people are coming."""
    js = (Path(__file__).resolve().parents[1]
          / "app/static/js/showcase-actions.js").read_text()
    fn = js[js.index("function counts("):js.index("function tallyHtml(")]
    assert "y.heads" in fn and "m.heads" in fn and "n.replies" in fn
    py = (Path(__file__).resolve().parents[1]
          / "backend/services/open_gig_digest.py").read_text()
    body = py[py.index("def _showcase_tally_for_digest"):]
    body = body[:body.index("\ndef ", 10)]
    assert 'if a == "no" else' in body


# ── the subject line ──────────────────────────────────────────────────────

def subject(rows):
    for r in rows:
        r.setdefault("_owner_artist_name", "Fridays Past")
    subj, _ = D._render_digest_email_live(
        salutation="Fridays Past", rows=[], booked_rows=rows,
        multi_artist_user=False)
    return subj


def test_the_subject_does_not_call_a_showcase_a_booking(cur):
    """"2 Bookings Next 4 Weeks" for two nights with no venue is the same
    mistake the slot badge was making, one line higher up."""
    a = mk_artist(cur)
    for d in (5, 6):
        mk_showcase(cur, a, mk_external(cur, a, days_out=d))
    subj = subject(rows_for(cur, a))
    assert subj == "2 Showcases Next 4 Weeks", subj


def test_a_confirmed_showcase_counts_with_the_bookings(cur):
    """It has a room and a date. That is a commitment like any other gig
    the artist logged themselves."""
    a = mk_artist(cur)
    mk_showcase(cur, a, mk_external(cur, a, days_out=5), status="confirmed")
    mk_showcase(cur, a, mk_external(cur, a, days_out=6))
    subj = subject(rows_for(cur, a))
    assert subj == "1 Booking + 1 Showcase Next 4 Weeks", subj


def test_an_ordinary_week_still_reads_the_way_it_did(cur):
    a = mk_artist(cur)
    mk_external(cur, a, days_out=4, venue="The Canyon")
    assert subject(rows_for(cur, a)) == "1 Booking Next 4 Weeks"


def test_the_section_heading_counts_the_rows_under_it(cur):
    """Found by rendering the owner's own digest: the subject stopped
    counting showcases as bookings and the heading over the list came
    along with it, so two gigs were listed under "Your upcoming gigs
    (0)"."""
    a = mk_artist(cur)
    for d in (5, 6):
        mk_showcase(cur, a, mk_external(cur, a, days_out=d))
    mk_external(cur, a, days_out=7, venue="The Canyon")
    html = render(rows_for(cur, a))
    assert "Your upcoming gigs (3)" in html


# ── and nothing else moved ────────────────────────────────────────────────

def test_one_calendar_row_is_printed_once(cur):
    """The showcase join can only multiply a row if one calendar entry
    somehow carries two live showcases. It must still print one night."""
    a = mk_artist(cur)
    e = mk_external(cur, a)
    mk_showcase(cur, a, e)
    mk_showcase(cur, a, e)
    assert len(rows_for(cur, a)) == 1


def test_another_artists_showcase_does_not_leak_in(cur):
    a = mk_artist(cur)
    b = mk_artist(cur, "Fifty Proof")
    e = mk_external(cur, a)
    mk_showcase(cur, b, e)        # same calendar row, wrong artist
    assert rows_for(cur, a)[0]["slots"][0]["status"] == "booked"
