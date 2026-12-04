"""Answering a venue's ask from the email, with no login.

2026-12-04, the owner, reading the ask-dates email:

    *"we have a button 'I can play this date', but not a 'Can't Play'
    button. Make these two buttons the same as the website 'I'm
    Available' and 'Can't Play', I'm assuming these buttons record the
    response without making user login to site? have a splash page that
    shows their response was registered."*

THE MISSING HALF WAS THE NO. The row carried one link, so an act that
could not play had no way to say so from the inbox -- and "has not
answered" and "answered no" are two different states the venue reads
differently (`gig_artist_declines`). An act with nothing to click simply
went silent, and silence is the state the venue's chase list keeps
asking about.

WHY A GET MUST NOT RECORD. Mail clients and security scanners fetch
every URL in a message before the recipient has read it, so a GET that
wrote would answer for people who never clicked -- and the NO is the
expensive one to get wrong, because the venue stops asking.
`/api/gig-response/{token}` made this decision first, and
`routes/waitlist.py` before it. So the email's buttons land on a page
that SHOWS the answer it is about to give, and one press gives it. That
page is also the splash: after the POST it says what was recorded and
offers the other answer.

ONE SET OF GATES. Neither branch writes anything itself -- `yes` calls
`join_waitlist` and `no` calls `mark_unavailable`, the same two route
functions the website's own buttons call. That is what makes the draft
check, the suspended venue, the ban, the roster rule, the past-date and
booked-slot refusals and the mutual exclusion between the two answers
apply here without a second copy to drift. A test that stubbed those
doors would be testing nothing, so these drive the real ones and read
the database afterwards.
"""
import datetime as _dt
import pathlib
import re

import pytest
from sqlalchemy import text

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
VL = pathlib.Path(__file__).resolve().parent.parent / "backend" / "services" / "venue_lineup.py"


# ── the two buttons in the email ──────────────────────────────────────

def test_the_row_offers_both_answers():
    from backend.services import venue_lineup as vl
    html = vl.answer_buttons_html(5, 7, 9)
    assert vl.ANSWER_YES_LABEL in html
    assert vl.ANSWER_NO_LABEL in html, (
        "the whole report: one link, so an act that could not play had no "
        "way to say so from the email")
    assert html.count("<a href=") == 2


def test_the_labels_are_the_ones_on_the_website():
    """A third wording for the same gesture leaves an artist unsure
    whether the email and the site are asking the same question.

    The bulk list writes its labels as JS \\u2019 escapes, so this looks
    for either spelling of the apostrophe -- searching the source only
    for the rendered character finds nothing in that file and the check
    then passes for the wrong reason.
    """
    from backend.services import venue_lineup as vl
    bulk = (APP / "static" / "js" / "artist-availability-bulk.js").read_text()
    flat = bulk.replace("\\u2019", "\u2019")
    assert vl.ANSWER_NO_LABEL == "Can\u2019t Play"
    assert vl.ANSWER_YES_LABEL == "I\u2019m Available"
    assert vl.ANSWER_NO_LABEL + "</button>" in flat
    assert vl.ANSWER_YES_LABEL + "</button>" in flat


def test_the_colours_are_the_calendars_own_pair():
    """CLAUDE.md: `#10b981` carries BLACK and `#ef4444` carries WHITE --
    black on a dark red is unreadable and light text on this green washes
    out. An email cannot ask a stylesheet, so the four values are inline
    in `venue_lineup`; this pins them to the page that owns them."""
    from backend.services import venue_lineup as vl
    assert (vl.ANSWER_YES, vl.ON_YES) == ("#10b981", "#000000")
    assert (vl.ANSWER_NO, vl.ON_NO) == ("#ef4444", "#ffffff")
    page = (APP / "artist-book-gigs.html").read_text()
    assert "#10b981" in page
    assert "#ef4444" in page


def test_no_user_means_no_buttons_rather_than_dead_ones():
    """An unsigned link cannot pass `check_artist_access`, and a button
    that 400s is worse than a button that is not there -- the "Mark Your
    Available Dates" link below it still works, because that one goes
    through the login."""
    from backend.services import venue_lineup as vl
    assert vl.answer_buttons_html(5, 7, None) == ""
    assert vl.answer_buttons_html(5, 7, 0) == ""


def test_the_links_point_at_the_confirm_page_not_a_write():
    from backend.services import venue_lineup as vl
    html = vl.answer_buttons_html(5, 7, 9)
    assert "/api/availability-response/" in html
    assert "a=yes" in html and "a=no" in html


def test_the_token_is_the_one_the_reminder_already_uses():
    """One token type and one max-age for answering a gig from an inbox."""
    from backend.services import venue_lineup as vl
    from backend.services import gig_reminders as GR
    html = vl.answer_buttons_html(5, 7, 9)
    tok = re.search(r"availability-response/([^?\"]+)\?", html).group(1)
    assert GR.read_response_token(tok) == {"g": 5, "a": 7, "u": 9}


def test_every_recipient_gets_its_own_signed_links():
    """The id is not decoration: `check_artist_access` is what the token
    path leans on, so the address and the id must come from one place.
    Same correction `waitlist._artist_addresses` made on 2026-11-30."""
    src = VL.read_text()
    assert "_nudge_recipient_pairs" in src
    body = src[src.index("def ask_dates("):]
    body = body[:body.index("\ndef ", 10)]
    assert "_nudge_recipient_pairs(db, aid)" in body, (
        "ask_dates must mint a token per recipient, not share one body")
    assert "user_id=uid" in body


# ── the page, and what it does and does not write ─────────────────────

@pytest.fixture
def ask(db, seed_entities):
    """A published, unbooked date at a hand-booking venue, with the act
    on its approved roster -- which is the only configuration the ask
    email is ever sent in."""
    when = (_dt.date.today() + _dt.timedelta(days=21)).isoformat()
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (900, 20, :d, '19:00', '22:00', 200.00, 'open', 0,
                'Live Band', 0)
    """), {"d": when})
    # The mode lives on the venue row, not in a side table.
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                    "WHERE id = 20"))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (20, 10, 'approved')
    """))
    db.commit()
    return {"gig_id": 900, "venue_id": 20, "artist_id": 10, "user_id": 1}


def _token(ask):
    from backend.services import gig_reminders as GR
    return GR.sign_response_token(ask["gig_id"], ask["artist_id"],
                                  ask["user_id"])


def _get(db, token, a=""):
    from backend.routes.gig_reminders import availability_response_page
    return availability_response_page(token=token, a=a, db=db)


def _post(db, token, answer):
    """Drive the real POST handler, synchronously.

    `asyncio.run` rather than `@pytest.mark.asyncio`: pytest-asyncio is
    not installed here, and an `async def test_` without it is COLLECTED,
    SKIPPED-as-passed-looking and never executed -- ten tests that said
    nothing while reading as coverage.

    The handler reads the form off the Request, so a tiny stand-in is
    enough. Note what is NOT stubbed: the two write doors. Which door
    runs is the whole question, so a fake `join_waitlist` would leave
    this file testing its own mock.
    """
    import asyncio
    import urllib.parse
    from starlette.requests import Request

    from backend.main import app
    from backend.routes.gig_reminders import availability_response_submit

    # A REAL starlette Request, because the handler carries
    # `@limiter.limit` and slowapi refuses anything else -- a hand-rolled
    # stand-in with just `.form()` raises before the handler is entered,
    # which is how this file first "passed" nothing at all.
    body = urllib.parse.urlencode({"a": answer}).encode()
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/availability-response/" + token,
        "raw_path": ("/api/availability-response/" + token).encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/x-www-form-urlencoded"),
            (b"content-length", str(len(body)).encode()),
            (b"host", b"testserver"),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "app": app,
    }

    async def _receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return asyncio.run(availability_response_submit(
        token=token, request=Request(scope, _receive), db=db))


def _said_yes(db, ask):
    return bool(db.execute(text("""
        SELECT 1 FROM gig_waitlist WHERE gig_id = :g AND artist_id = :a
    """), {"g": ask["gig_id"], "a": ask["artist_id"]}).fetchone())


def _said_no(db, ask):
    from backend.services import gig_reminders as GR
    return GR.has_declined(db, ask["gig_id"], ask["artist_id"])


def test_a_get_records_nothing(db, ask):
    """The whole reason this is two requests. A mail scanner fetching both
    links would otherwise answer twice for an artist who never clicked."""
    tok = _token(ask)
    r1 = _get(db, tok, "yes")
    r2 = _get(db, tok, "no")
    assert r1.status_code == 200 and r2.status_code == 200
    assert not _said_yes(db, ask)
    assert not _said_no(db, ask), (
        "a GET must never record -- least of all the NO, which stops the "
        "venue asking")


def test_the_get_page_names_the_venue_and_the_date(db, ask):
    body = _get(db, _token(ask), "yes").body.decode()
    assert "Bobs Bar" in body
    assert "Nothing is recorded until you press" in body


def test_the_get_page_offers_both_answers_whichever_was_pressed(db, ask):
    from backend.services import venue_lineup as vl
    for want in ("yes", "no", ""):
        body = _get(db, _token(ask), want).body.decode()
        assert vl.ANSWER_YES_LABEL in body, want
        assert vl.ANSWER_NO_LABEL in body, want


def test_a_post_yes_records_availability(db, ask):
    res = _post(db, _token(ask), "yes")
    assert res.status_code == 200
    body = res.body.decode()
    assert "down as available" in body
    assert _said_yes(db, ask)
    assert not _said_no(db, ask)


def test_a_post_no_records_the_decline(db, ask):
    res = _post(db, _token(ask), "no")
    assert res.status_code == 200
    assert "noted" in res.body.decode()
    assert _said_no(db, ask)


def test_the_two_answers_stay_mutually_exclusive(db, ask):
    """`mark_unavailable` withdraws any availability row first. The token
    path gets that for free BECAUSE it calls that door rather than writing
    its own row -- a second copy here would have been the obvious place to
    forget it."""
    _post(db, _token(ask), "yes")
    assert _said_yes(db, ask)
    _post(db, _token(ask), "no")
    assert _said_no(db, ask)
    assert not _said_yes(db, ask), (
        "an act holding both would sit on the venue's roster and its "
        "declined list at once")


def test_and_back_again(db, ask):
    """`join_waitlist` calls `clear_decline` unconditionally, which is the
    only way a no becomes a yes since the owner collapsed the two
    controls."""
    _post(db, _token(ask), "no")
    _post(db, _token(ask), "yes")
    assert _said_yes(db, ask)
    assert not _said_no(db, ask)


def test_the_splash_offers_the_other_answer(db, ask):
    """An act that pressed the wrong button in an inbox has no other way
    back without signing in."""
    from backend.services import venue_lineup as vl
    yes = (_post(db, _token(ask), "yes")).body.decode()
    assert vl.ANSWER_NO_LABEL in yes
    no = (_post(db, _token(ask), "no")).body.decode()
    assert vl.ANSWER_YES_LABEL in no


def test_a_draft_is_refused_with_its_own_reason(db, ask):
    """The gates come from the real doors. `block_if_draft` is the one an
    ask email could genuinely race -- the venue un-publishes the night
    after sending -- and a page reading "nothing happened" would look like
    a broken link."""
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = :g"),
               {"g": ask["gig_id"]})
    db.commit()
    res = _post(db, _token(ask), "yes")
    assert res.status_code == 409
    assert "could not record" in res.body.decode()
    assert not _said_yes(db, ask)


def test_a_past_date_is_refused(db, ask):
    db.execute(text("UPDATE gigs SET date = :d WHERE id = :g"),
               {"d": (_dt.date.today() - _dt.timedelta(days=3)).isoformat(),
                "g": ask["gig_id"]})
    db.commit()
    res = _post(db, _token(ask), "yes")
    assert res.status_code == 409
    assert not _said_yes(db, ask)


def test_a_rubbish_token_is_an_expired_page_not_a_crash(db):
    res = _get(db, "not-a-real-token", "yes")
    assert res.status_code == 400
    assert "no longer valid" in res.body.decode()


def test_a_rubbish_answer_is_refused(db, ask):
    res = _post(db, _token(ask), "maybe")
    assert res.status_code == 400
    assert not _said_yes(db, ask)
    assert not _said_no(db, ask)


def test_a_token_for_a_deleted_user_cannot_answer(db, ask):
    """A real `users` row is loaded and handed in as `user`, which is what
    makes `check_artist_access` the real gate rather than a bypassed one.
    A fabricated object with just an `.id` would satisfy both handlers
    today and stop being a check the moment either reads another field."""
    from backend.services import gig_reminders as GR
    tok = GR.sign_response_token(ask["gig_id"], ask["artist_id"], 99999)
    res = _post(db, tok, "yes")
    assert res.status_code == 400
    assert not _said_yes(db, ask)


def test_a_token_for_somebody_elses_act_is_refused(db, ask):
    """The token names the act, so this is `check_artist_access` doing its
    job -- signed for a real user who has no access to artist 10."""
    from backend.services import gig_reminders as GR
    tok = GR.sign_response_token(ask["gig_id"], ask["artist_id"], 2)
    res = _post(db, tok, "yes")
    assert res.status_code in (403, 409, 500)
    assert not _said_yes(db, ask)
