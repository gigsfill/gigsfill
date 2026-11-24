"""The invite email's pitch describes the venue that is sending it.

2026-11-24. The owner asked for the Invite Artists dialog's prefilled
NOTE to stop promising auto-booking at a `venue_books` venue. The note is
a quoted paragraph near the END of that email. The numbered list above it
is the actual pitch, and it made the same claim twice, in the venue's
voice:

    1. Their open dates, in one place -- ... book the ones you can play
       automatically ...
    2. Book without waiting on a reply -- As a preferred artist you can
       book their open gigs directly.

So fixing only the note would have left the email telling The Aztec's
acts, in bold, the one thing they cannot do there.

Item 5 was wrong on a different axis, and worse, because it is a promise
about money: *"Paid the day after the show -- The payment goes out
automatically the day after you play."* Both real venues are on a free
trial, where GigsFill processes nothing and the venue pays the act
directly -- so every invitation sent made a payment promise nothing
would keep.

ONE email covers every venue ticked in the dialog, so each claim is
checked across all of them and a send spanning both answers claims
NEITHER. That is also the fallback when the modes cannot be read at all:
an email to someone else's artists should promise nothing when we are
unsure.
"""
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.routes.me import _invite_modes, _invite_render_email

AZTEC = 21          # venue_books, free trial
WOLFE = 19          # artist_books, free trial
FULLSVC = 7         # artist_books, full service
HAND_FULL = 8       # venue_books, full service


@pytest.fixture()
def vdb():
    """Just the three tables the two mode services read."""
    engine = create_engine("sqlite:///:memory:")
    s = sessionmaker(bind=engine)()
    s.execute(text("CREATE TABLE venues (id INTEGER PRIMARY KEY, venue_name TEXT, "
                   "booking_mode TEXT, is_test INTEGER DEFAULT 0)"))
    s.execute(text("CREATE TABLE venue_payment_overrides (venue_id INTEGER, "
                   "payments_suspended INTEGER, billing_mode TEXT)"))
    s.execute(text("CREATE TABLE venue_billing_mode_history (id INTEGER PRIMARY KEY, "
                   "venue_id INTEGER, mode TEXT, changed_at TEXT, changed_by INTEGER, "
                   "source TEXT)"))
    rows = [
        (AZTEC, "The Aztec Shawnee Theater", "venue_books", 1),
        (WOLFE, "Wolfe Canyon Taphouse", "artist_books", 1),
        (FULLSVC, "Paying Room", "artist_books", 0),
        (HAND_FULL, "Curated And Paying", "venue_books", 0),
    ]
    for vid, name, mode, trial in rows:
        s.execute(text("INSERT INTO venues (id, venue_name, booking_mode) "
                       "VALUES (:i, :n, :m)"), {"i": vid, "n": name, "m": mode})
        if trial:
            # A free trial is `payments_suspended` with a NULL billing_mode.
            s.execute(text("INSERT INTO venue_payment_overrides "
                           "(venue_id, payments_suspended, billing_mode) "
                           "VALUES (:i, 1, NULL)"), {"i": vid})
    s.commit()
    yield s
    s.close()


def _v(vdb, *ids, key="id"):
    out = []
    for i in ids:
        name = vdb.execute(text("SELECT venue_name FROM venues WHERE id = :i"),
                           {"i": i}).scalar()
        out.append({key: i, "venue_name": name})
    return out


def _render(vdb, venues, db=None):
    _subject, html = _invite_render_email(
        "act@example.com", "Jo", venues, "a note from the venue",
        "https://gigsfill.com/s", "https://gigsfill.com/d",
        "https://gigsfill.com/l", False, db=db)
    return html


# ── the claims, named once ────────────────────────────────────────────
BOOKS_YOURSELF = ("book the ones you can play automatically",
                  "book their open gigs directly")
VENUE_CURATES = ("fill in your availability", "curates the calendar")
GIGSFILL_PAYS = "automatically the day after you play"
VENUE_PAYS = "GigsFill is not processing the payment"


def test_a_hand_booking_venue_does_not_offer_its_acts_booking(vdb):
    html = _render(vdb, _v(vdb, AZTEC), db=vdb)
    for claim in BOOKS_YOURSELF:
        assert claim not in html, (
            "the invite tells a hand-booked venue's acts they can book: %r" % claim)
    for said in VENUE_CURATES:
        assert said in html, "the invite never says what actually happens: %r" % said


def test_a_free_trial_venue_does_not_promise_a_gigsfill_payout(vdb):
    """The Aztec pays its acts directly. The email said otherwise."""
    html = _render(vdb, _v(vdb, AZTEC), db=vdb)
    assert GIGSFILL_PAYS not in html, (
        "the invite promises a GigsFill payout at a venue where GigsFill "
        "processes no money")
    assert VENUE_PAYS in html
    # The same sentence `billing_mode.disclosure` gives artists everywhere
    # else, so nobody is told two different things about who pays them.
    assert "pay you directly" in html


def test_an_artist_books_full_service_venue_keeps_the_original_pitch(vdb):
    html = _render(vdb, _v(vdb, FULLSVC), db=vdb)
    for claim in BOOKS_YOURSELF:
        assert claim in html, "the open-booking pitch lost %r" % claim
    assert GIGSFILL_PAYS in html
    assert VENUE_PAYS not in html


def test_the_two_axes_are_independent(vdb):
    """Hand-booked AND paid through GigsFill is a real combination."""
    html = _render(vdb, _v(vdb, HAND_FULL), db=vdb)
    for claim in BOOKS_YOURSELF:
        assert claim not in html
    assert GIGSFILL_PAYS in html, (
        "booking mode is deciding the payment sentence")


def test_one_email_across_both_processes_claims_neither(vdb):
    html = _render(vdb, _v(vdb, AZTEC, FULLSVC), db=vdb)
    for claim in BOOKS_YOURSELF:
        assert claim not in html, "claims booking for a send that includes a curated room"
    for said in VENUE_CURATES:
        assert said not in html, "claims curation for a send that includes an open room"
    assert GIGSFILL_PAYS not in html and VENUE_PAYS not in html
    assert "says who pays it" in html, "the mixed send never explains itself"


def test_one_email_across_both_payers_claims_neither(vdb):
    """Same booking process, different payers."""
    html = _render(vdb, _v(vdb, WOLFE, FULLSVC), db=vdb)
    # Booking is unanimous here, so that pitch stands.
    for claim in BOOKS_YOURSELF:
        assert claim in html
    assert GIGSFILL_PAYS not in html and VENUE_PAYS not in html


def test_without_a_session_it_promises_nothing(vdb):
    """A caller that forgets `db` sends a true email, not a wrong one."""
    html = _render(vdb, _v(vdb, AZTEC), db=None)
    for claim in BOOKS_YOURSELF + VENUE_CURATES:
        assert claim not in html
    assert GIGSFILL_PAYS not in html and VENUE_PAYS not in html


def test_the_resend_path_resolves_its_venues_too(vdb):
    """It builds its venue list with `venue_id`, not `id`.

    Two call sites, two spellings -- and a mode lookup that quietly found
    neither would send the mode-neutral copy forever while looking
    correct.
    """
    assert _invite_modes(vdb, _v(vdb, AZTEC, key="venue_id")) == ("hand", "direct")
    assert _invite_modes(vdb, _v(vdb, FULLSVC, key="venue_id")) == ("open", "gigsfill")


def test_an_unreadable_venue_falls_to_claiming_nothing(vdb):
    assert _invite_modes(vdb, [{"venue_name": "No id at all"}]) == ("mixed", "mixed")
    assert _invite_modes(None, _v(vdb, AZTEC)) == ("mixed", "mixed")
    assert _invite_modes(vdb, []) == ("mixed", "mixed")


def test_the_modes_are_read_through_the_services_that_own_them(vdb):
    """`'Venue_Books'` is hand-booking to `normalize()` and not to `=`."""
    vdb.execute(text("UPDATE venues SET booking_mode = '  Venue_Books ' WHERE id = :i"),
                {"i": FULLSVC})
    vdb.commit()
    books, _pays = _invite_modes(vdb, _v(vdb, FULLSVC))
    assert books == "hand", (
        "odd casing reads as artist_books, so the email would promise that "
        "venue's acts booking they do not have")


def test_positive_control_the_renders_actually_differ(vdb):
    assert _render(vdb, _v(vdb, AZTEC), db=vdb) != _render(vdb, _v(vdb, FULLSVC), db=vdb)
