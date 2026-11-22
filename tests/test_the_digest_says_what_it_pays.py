"""The morning digest: what it says a night pays, and who it asks for what.

2026-11-22. The owner read his own digest and reported two things:

    *"dec 4 Aztec, shows pay amounts that are wrong"*
    *"we should add a badge like we do with Showcase, saying 'Marked as
    Available' if artist has it marked ...otherwise, if venue is like aztec
    and wanting artist to mark all availability, instead of listing all gigs
    on this email, add a section alerting artist, Aztec looking for
    availability for its calendar"*

Two real defects sat behind the first, both only in the branch that runs for
a user with MORE THAN ONE artist -- which is why the 2026-11-20 sweep that
put every pay surface onto the three-state formatter walked past them:

  1. `pay_display` -- this artist's own per-lineup quote -- was copied onto
     the slot once, from whichever artist contributed it first, and then
     printed beside every artist's name. A Full-Band-only act on a laddered
     gig was quoted the versatile act's RANGE. The error runs downward: it
     told a band a $400 night might pay $200.
  2. `v.get("effective_pay") or 0` collapsed an unpriced slot to "$0.00".
     Pay has three states and NULL is TBD, not free.

Driven against the production schema, because every one of these properties
is a property of a QUERY plus a renderer, and a source grep over either
would pass on the comment explaining the bug.
"""
import datetime as _dt
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def db_path():
    """A database built by production's own `setup_database()`.

    Module-scoped: `setup_database()` is a 1.6k-line function and building
    it per test made this file the slowest in the suite. Every test below
    writes under its own id range and reads back only its own rows.
    """
    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-digestpay-")
    path = os.path.join(tmp, "digest.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    return path


@pytest.fixture
def cur(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    yield conn.cursor()
    conn.commit()
    conn.close()


def _soon(days=7):
    return (_dt.date.today() + _dt.timedelta(days=days)).isoformat()


def _text(html):
    """The email as a reader sees it, so an assertion cannot pass on a
    figure that is only in a style attribute or an href."""
    import html as _h
    t = re.sub(r"<br\s*/?>", "\n", html or "")
    t = re.sub(r"</(tr|p|div|h2|h3|td)>", "\n", t)
    return _h.unescape(re.sub(r"<[^>]+>", "", t))


# ── a user with two acts, one versatile and one Full-Band-only ──────────
#
# The gig prices by LINEUP: Solo/Duo $200, Trio $300, Full Band $400. So
# the versatile act is quoted a range and the Full-Band act a single rung,
# and the bug was that both were shown whatever the first one got.

def _two_acts_one_laddered_gig(cur, *, slot_pay=200):
    cur.execute("""INSERT OR REPLACE INTO users
                     (id, first_name, last_name, email, password, is_admin)
                   VALUES (9101, 'P', 'Ay', 'pay@t.test', 'h', 'false')""")
    # Versatile act first by id, so it is the one `_merge_gig_variants`
    # copies the slot from -- the exact ordering that produced the bug.
    cur.execute("""INSERT OR REPLACE INTO artists
                     (id, user_id, name, city, state, artist_type,
                      band_formats, styles, latitude, longitude)
                   VALUES (9110, 9101, 'Versatile', 'Shawnee', 'KS',
                           'Live Band', 'Solo,Duo,Trio,Full Band', 'Rock',
                           39.0175, -94.8058),
                          (9111, 9101, 'Full Band Only', 'Shawnee', 'KS',
                           'Live Band', 'Full Band', 'Rock',
                           39.0175, -94.8058)""")
    cur.execute("""INSERT OR REPLACE INTO venues
                     (id, user_id, venue_name, city, state, booking_mode,
                      latitude, longitude, payment_status)
                   VALUES (9120, 9101, 'Ladder Room', 'Shawnee', 'KS',
                           'artist_books', 39.0175, -94.8058, 'active')""")
    for aid in (9110, 9111):
        cur.execute("""INSERT OR REPLACE INTO preferred_artists
                         (venue_id, artist_id, status)
                       VALUES (9120, ?, 'approved')""", (aid,))
    cur.execute("DELETE FROM gig_slots WHERE gig_id = 9130")
    cur.execute("DELETE FROM gigs WHERE id = 9130")
    cur.execute("""INSERT INTO gigs
                     (id, venue_id, date, start_time, end_time, pay,
                      status, is_multi_slot, artist_type, band_formats,
                      styles, is_draft,
                      pay_solo, pay_duo, pay_trio, pay_full_band)
                   VALUES (9130, 9120, ?, '20:00', '23:00', 200, 'open',
                           1, 'Live Band', 'Solo,Duo,Trio,Full Band',
                           'Rock', 0, 20000, 20000, 30000, 40000)""",
                (_soon(),))
    cur.execute("""INSERT INTO gig_slots
                     (id, gig_id, slot_number, start_time, end_time, pay,
                      status, artist_type, band_formats, styles, deal_type)
                   VALUES (9140, 9130, 1, '20:00', '23:00', ?, 'open',
                           'Live Band', 'Solo,Duo,Trio,Full Band', 'Rock',
                           'flat')""", (slot_pay,))
    cur.connection.commit()


def _digest(cur, user_id=9101):
    from backend.services import open_gig_digest as d
    return d.build_digest_for_user(cur, user_id)


def _slot_line(body, needle="Ladder Room"):
    lines = [l.strip() for l in _text(body).splitlines() if l.strip()]
    for i, l in enumerate(lines):
        if needle in l:
            # The slot line is the one after the venue line.
            return lines[i + 1] if i + 1 < len(lines) else ""
    return ""


def test_each_act_is_quoted_its_own_rung(cur):
    """The reported bug. Both acts match the slot, so both appear on the
    line; the Full-Band-only act's quote is a flat $400 and the versatile
    act's is the range. Printing one figure for both is the defect."""
    _two_acts_one_laddered_gig(cur)
    out = _digest(cur)
    assert out["ok"], out["reason"]
    line = _slot_line(out["body"])
    assert "Versatile" in line and "Full Band Only" in line, line

    # Each name followed by ITS own figure. Anchored to the name so a test
    # cannot pass on the right figure appearing anywhere on the line.
    m_full = re.search(r"Full Band Only\s+(\$[\d,.]+(?:\s*[-–]\s*\$[\d,.]+)?)",
                       line)
    m_vers = re.search(r"Versatile\s+(\$[\d,.]+(?:\s*[-–]\s*\$[\d,.]+)?)",
                       line)
    assert m_full, line
    assert m_vers, line
    assert m_full.group(1).strip() == "$400.00", line
    assert "200" in m_vers.group(1) and "400" in m_vers.group(1), line


def test_the_two_quotes_are_not_the_same_string(cur):
    """The property that actually failed, stated without naming figures: a
    versatile act and a Full-Band-only act cannot be quoted identically on
    a gig that prices by lineup. This is the assertion that would have
    caught it had it existed, whatever the ladder's numbers were."""
    _two_acts_one_laddered_gig(cur)
    line = _slot_line(_digest(cur)["body"])
    quotes = re.findall(
        r"(?:Versatile|Full Band Only)\s+(\$[\d,.]+(?:\s*[-–]\s*\$[\d,.]+)?)",
        line)
    assert len(quotes) == 2, line
    assert quotes[0] != quotes[1], (
        "both acts were quoted %r -- pay_display is being shared" % quotes[0])


def test_an_unpriced_slot_says_tbd_and_never_zero(cur):
    """`or 0` printed "$0.00" for a night nobody had priced, in the highest
    volume artist-facing email there is. NULL pay is TBD; 0 is a real
    answer meaning the gig pays nothing, and a venue that has not decided
    must not be shown as one that has."""
    _two_acts_one_laddered_gig(cur, slot_pay=None)
    # No ladder either, or the rungs would answer for the absent slot pay.
    cur.execute("""UPDATE gigs SET pay = NULL, pay_solo = NULL, pay_duo = NULL,
                     pay_trio = NULL, pay_full_band = NULL WHERE id = 9130""")
    cur.connection.commit()
    line = _slot_line(_digest(cur)["body"])
    assert "Versatile" in line, line
    assert "$0.00" not in line, line
    assert "TBD" in line, line


def test_a_priced_zero_still_reads_as_zero(cur):
    """The inverse, so the fix above cannot be "print TBD for anything
    falsy". A venue that really entered 0 has answered -- CLAUDE.md's three
    states -- and a charity night must not be advertised as undecided."""
    _two_acts_one_laddered_gig(cur, slot_pay=0)
    cur.execute("""UPDATE gigs SET pay = 0, pay_solo = NULL, pay_duo = NULL,
                     pay_trio = NULL, pay_full_band = NULL WHERE id = 9130""")
    cur.connection.commit()
    line = _slot_line(_digest(cur)["body"])
    assert "$0.00" in line, line
    assert "TBD" not in line, line


# ── the hand-booking venue's section ────────────────────────────────────

def _hand_booking_venue(cur, *, marked=False, preferred=True, drafted=False):
    """A hand-booking venue, and an act in a town of its own.

    The coordinates are 1,300 miles from `_two_acts_one_laddered_gig`'s,
    and that is load-bearing. The database is module-scoped, so with both
    fixtures in Shawnee the OTHER test's `artist_books` venue sat 0.0 miles
    from this act and arrived in its digest as a nearby non-preferred gig
    -- which made `test_the_email_is_still_sent_when_this_is_all_there_is`
    pass whether or not the guard it tests exists. A surviving mutant
    caught it; the assertion on `nearby` in that test is the second lock.
    """
    cur.execute("""INSERT OR REPLACE INTO users
                     (id, first_name, last_name, email, password, is_admin)
                   VALUES (9201, 'H', 'B', 'hb@t.test', 'h', 'false')""")
    cur.execute("""INSERT OR REPLACE INTO artists
                     (id, user_id, name, city, state, artist_type,
                      band_formats, styles, latitude, longitude)
                   VALUES (9210, 9201, 'Roster Act', 'Bangor', 'ME',
                           'Live Band', 'Full Band', 'Rock',
                           44.8012, -68.7778)""")
    cur.execute("""INSERT OR REPLACE INTO venues
                     (id, user_id, venue_name, city, state, booking_mode,
                      latitude, longitude, payment_status)
                   VALUES (9220, 9201, 'Roster Room', 'Bangor', 'ME',
                           'venue_books', 44.8012, -68.7778, 'active')""")
    cur.execute("DELETE FROM preferred_artists WHERE venue_id = 9220")
    if preferred:
        cur.execute("""INSERT INTO preferred_artists
                         (venue_id, artist_id, status)
                       VALUES (9220, 9210, 'approved')""")
    # 9250..9299 belong to `_many_dates`, and the database is
    # module-scoped: without clearing them here, that test's twelve nights
    # stay on the board for every test after it and four of them failed on
    # rows they never created. Same shape as the Shawnee/Bangor collision
    # a surviving mutant exposed earlier in this file.
    cur.execute("DELETE FROM gig_slots WHERE gig_id BETWEEN 9230 AND 9299")
    cur.execute("DELETE FROM gig_waitlist WHERE gig_id BETWEEN 9230 AND 9299")
    cur.execute("DELETE FROM gigs WHERE id BETWEEN 9230 AND 9299")
    cur.execute("""INSERT INTO gigs
                     (id, venue_id, date, start_time, end_time, pay, status,
                      is_multi_slot, artist_type, band_formats, styles,
                      is_draft, title)
                   VALUES (9230, 9220, ?, '20:00', '23:00', 300, 'open',
                           1, 'Live Band', 'Full Band', 'Rock', ?,
                           'Roster Night')""", (_soon(), 1 if drafted else 0))
    cur.execute("""INSERT INTO gig_slots
                     (id, gig_id, slot_number, start_time, end_time, pay,
                      status, artist_type, band_formats, styles, deal_type)
                   VALUES (9240, 9230, 1, '20:00', '23:00', 300, 'open',
                           'Live Band', 'Full Band', 'Rock', 'flat')""")
    if marked:
        cur.execute("""INSERT INTO gig_waitlist
                         (gig_id, artist_id, source, offer_declined)
                       VALUES (9230, 9210, 'availability', 0)""")
    cur.connection.commit()


def test_a_hand_booking_venue_gets_a_section_not_a_gig_row(cur):
    """*"instead of listing all gigs on this email, add a section alerting
    artist"*. Its dates are not offers: nobody books them, so they must not
    appear under a heading that says the artist can."""
    _hand_booking_venue(cur)
    out = _digest(cur, 9201)
    assert out["ok"], out["reason"]
    t = _text(out["body"])
    assert "Venues waiting on your availability" in t
    assert "Roster Room" in t
    # And NOT in the bookable list.
    bookable = t.split("Open gigs you can book")
    if len(bookable) > 1:
        assert "Roster Room" not in bookable[1].split(
            "Nearby open gigs")[0]
    assert out["counts"]["open"] == 0, out["counts"]


def test_the_badge_appears_only_once_the_act_has_answered(cur):
    """*"add a badge like we do with Showcase, saying 'Marked as
    Available'"*. Both directions, because a badge that is always on says
    nothing and one that is never on is the same as absent."""
    _hand_booking_venue(cur, marked=False)
    assert "Marked as Available" not in _text(_digest(cur, 9201)["body"])
    _hand_booking_venue(cur, marked=True)
    assert "Marked as Available" in _text(_digest(cur, 9201)["body"])


def test_the_section_counts_what_is_still_unanswered(cur):
    """The number is the reason the email is worth opening: a venue with
    nine dates and one answer needs to read as eight outstanding."""
    _hand_booking_venue(cur, marked=False)
    t = _text(_digest(cur, 9201)["body"])
    assert "1 open date waiting on your availability" in t, t
    _hand_booking_venue(cur, marked=True)
    t = _text(_digest(cur, 9201)["body"])
    assert "answered all 1 of their open dates" in t, t


def _many_dates(cur, n, answered=0):
    """One hand-booking venue with `n` upcoming dates, `answered` of them
    marked. The premise of `booking_mode` is a venue publishing a year at
    once, so `n` here is the realistic case, not the extreme one."""
    _hand_booking_venue(cur)
    # The helper creates gig 9230 as well. Left in place it would make the
    # venue's date count n+1 and every assertion below off by one -- which
    # is exactly how this test first failed.
    cur.execute("DELETE FROM gig_waitlist WHERE gig_id = 9230")
    cur.execute("DELETE FROM gig_slots WHERE gig_id = 9230")
    cur.execute("DELETE FROM gigs WHERE id = 9230")
    for i in range(n):
        gid = 9250 + i
        cur.execute("""INSERT INTO gigs
                         (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, band_formats,
                          styles, is_draft, title)
                       VALUES (?, 9220, ?, '20:00', '23:00', 300, 'open',
                               1, 'Live Band', 'Full Band', 'Rock', 0, ?)""",
                    (gid, _soon(7 + i), "Night %d" % (i + 1)))
        cur.execute("""INSERT INTO gig_slots
                         (gig_id, slot_number, start_time, end_time, pay,
                          status, artist_type, band_formats, styles,
                          deal_type)
                       VALUES (?, 1, '20:00', '23:00', 300, 'open',
                               'Live Band', 'Full Band', 'Rock', 'flat')""",
                    (gid,))
        if i < answered:
            cur.execute("""INSERT INTO gig_waitlist
                             (gig_id, artist_id, source, offer_declined)
                           VALUES (?, 9210, 'availability', 0)""", (gid,))
    cur.connection.commit()


def test_the_section_does_not_list_the_dates(cur):
    """2026-11-22, the owner: *"for venues looking for availability, we do
    not want to list all of the gigs they want a response on, could be too
    many. instead just a link to the calendar listing them all so they can
    act makes the most sense."*

    This was the one section of the digest whose length had no ceiling --
    a venue that publishes a year at once would push every bookable gig
    below the fold. Asserted by TITLE rather than by counting lines,
    because a title is what a listing would inevitably carry and a line
    count would pass on a listing that happened to be terse.
    """
    _many_dates(cur, 12)
    body = _digest(cur, 9201)["body"]
    t = _text(body)
    assert "Roster Room" in t, t
    listed = [i for i in range(1, 13) if ("Night %d" % i) in t]
    assert not listed, "the section listed its dates: %s" % listed
    # It still says HOW MANY, and still links somewhere that can act.
    assert "12 open dates waiting on your availability" in t, t
    assert "avail_venue=9220" in body, body[:400]


def test_the_section_names_the_soonest_unanswered_date(cur):
    """The one per-date fact kept, because it is the only one that changes
    what the artist does today. It must be the soonest UNANSWERED date, not
    the soonest date -- answering the first four and being told the soonest
    is the one already handled would read as the email not noticing."""
    _many_dates(cur, 5, answered=2)
    t = _text(_digest(cur, 9201)["body"])
    assert "You have marked 2 of 5" in t, t
    assert "3 still waiting on you" in t, t
    # Dates run 7..11 days out and the first two are answered, so the
    # soonest outstanding is day 9, never day 7.
    import datetime as _d
    soonest = (_d.date.today() + _d.timedelta(days=9)).strftime("%a, %b %d, %Y")
    answered = (_d.date.today() + _d.timedelta(days=7)).strftime("%a, %b %d, %Y")
    assert soonest in t, (soonest, t)
    assert answered not in t, (answered, t)


def test_the_link_lands_on_the_venues_own_date_list(cur):
    """Not the bare calendar. The collapsed calendar hides anything beyond
    the 50-mile default (2026-11-22a) and a hand-booking venue the artist
    is rostered at can be any distance away, so the month view is the one
    surface that would NOT show these dates. `?tab=` is this page's
    convention and `#hash` is inert (CLAUDE.md)."""
    _hand_booking_venue(cur)
    body = _digest(cur, 9201)["body"]
    import re as _re
    m = _re.search(r"href='(https://gigsfill\.com/app/artist-book-gigs[^']*)'",
                   body)
    assert m, body[:400]
    url = m.group(1)
    assert "artist_id=9210" in url, url
    assert "avail_venue=9220" in url, url
    assert "#" not in url, url


def test_the_page_reads_the_deep_link_the_email_sends(cur):
    """The two halves, pinned together. A link nothing reads is a link that
    silently drops the artist on the Calendar tab -- which is exactly how
    `?tab=` came to be added in the first place (2026-11-17)."""
    init = open(os.path.join(ROOT, "app", "static", "js",
                             "artist-book-gigs-init.js"),
                encoding="utf-8").read()
    assert "avail_venue" in init, (
        "the digest sends ?avail_venue= and the page does not read it")
    assert "_abgAvailBulkOpen" in init, (
        "the deep link does not open the bulk availability list")
    # And the page actually loads the module that defines that function.
    page = open(os.path.join(ROOT, "app", "artist-book-gigs.html"),
                encoding="utf-8").read()
    assert "artist-availability-bulk.js" in page, (
        "artist-book-gigs.html does not load artist-availability-bulk.js, "
        "so the deep link would open nothing")


def test_an_act_off_the_roster_is_not_asked(cur):
    """A hand-booking venue's dates are its approved roster's to see
    (`gig_visibility.roster_only_sql`, the owner's Aztec report). Asking a
    stranger to answer a date its own calendar does not show it would be a
    second door into the calendar this rule exists to close."""
    _hand_booking_venue(cur, preferred=False)
    out = _digest(cur, 9201)
    body = out["body"] or ""
    assert "Roster Room" not in _text(body)


def test_an_act_that_answered_keeps_seeing_the_night(cur):
    """The one exception, and the reason for it: an act that marked itself
    available and then lost preferred status must not watch the date it is
    holding disappear. Hiding it is the only case where the rule destroys
    work already done."""
    _hand_booking_venue(cur, preferred=False, marked=True)
    t = _text(_digest(cur, 9201)["body"])
    assert "Roster Room" in t
    assert "Marked as Available" in t


def test_a_draft_is_never_asked_about(cur):
    """An artist cannot SEE an unpublished date, so inviting them to answer
    it sends them to a page that does not exist for them."""
    _hand_booking_venue(cur, drafted=True)
    out = _digest(cur, 9201)
    assert "Roster Room" not in _text(out["body"] or "")


def test_the_email_is_still_sent_when_this_is_all_there_is(cur):
    """The regression the booking-mode filter could have caused. Taking a
    hand-booking venue's gigs out of the bookable list empties `all_open`
    for an act that plays nowhere else -- and the old guard returned
    "nothing to send", so the artists this section is written FOR would
    have been the only ones never to get it. Under-inclusive and silent,
    which is the direction CLAUDE.md warns about."""
    _hand_booking_venue(cur)
    out = _digest(cur, 9201)
    assert out["ok"] is True, out["reason"]
    assert out["counts"]["open"] == 0
    assert out["counts"]["booked"] == 0
    # Nearby too, or the guard is never the thing keeping the email alive
    # and this test passes on another fixture's venue.
    assert out["counts"]["nearby"] == 0, out["counts"]
    assert out["counts"]["availability"] == 1


def test_the_digest_never_leaks_that_the_venue_picked_someone(cur):
    """*"they shouldn't receive any confirmation until Aztec says this
    schedule is final."* A pick is private. The digest reads the same
    waitlist row the pick is stored on, so this is one `picked_at` away
    from telling an artist it has the gig before the venue has sent
    anything."""
    _hand_booking_venue(cur, marked=True)
    # The venue and gig names above deliberately avoid every word this
    # test forbids. The first version called them "Hand Picked Hall" and
    # "Picked Night" and failed on its own fixture -- the same self-match
    # that has bitten source checks in this repo nine times.
    cur.execute("""UPDATE gig_waitlist
                      SET picked_at = datetime('now'), picked_slot_id = 9240
                    WHERE gig_id = 9230 AND artist_id = 9210""")
    cur.connection.commit()
    t = _text(_digest(cur, 9201)["body"])
    low = t.lower()
    for word in ("picked", "chosen", "selected", "you got", "confirmed"):
        assert word not in low, "digest leaked the pick: %r in body" % word
    # It still says what IS the artist's own to know.
    assert "Marked as Available" in t
