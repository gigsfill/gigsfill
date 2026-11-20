"""Tribute needs a name, and the venue never types it.

2026-11-20, the owner:

    *"Also, make sure where the artist chooses Tribute as a Repertoire,
    the text box that opens, make sure we force them to put an entry in
    here. Everywhere...When Venues create gigs and click Tribute as an
    option, when a band that matches that, we can automatically put what
    they typed in for this. Artist never has to type it again, we have it
    on their Artist Edit or New Artist sign up...no artists have this
    checked now, so not an issue for existing..."*

Two halves, and the second is why the first matters. A venue ticks Tribute
to say what it is *looking for*; the NAME is a fact about the act that got
booked, read back off `artists.tribute_to`. So an artist who ticks Tribute
and types nothing does not just leave their own profile thin -- they become
a tribute act to nobody on a flyer, in an email and on a contract, with no
one left to ask.

Four gates, and the server is the one that counts, because the three
editors are three places to forget:

  * `app/signup-new.html` + `signup-new-init.js` -- took whatever was in
    the box, blank included.
  * `artist.edit.js` -- autosaved a blank happily.
  * the Add Artist modal in `user-profile.js` -- already refused it.
  * `artists._clean_repertoire` -- now refuses the pair, judged against
    the stored row so a one-field autosave is not punished for the gap in
    its own request.

The owner's last clause is the part that made this cheap: no artist has
Tribute ticked today, so there is no existing row to migrate.
"""
import itertools
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import artists as ar
from backend.services import gig_pay

ROOT = pathlib.Path(__file__).resolve().parent.parent
_ids = itertools.count(700)


# ── the server rule ────────────────────────────────────────────────────
def test_tribute_with_a_name_is_fine():
    rep, trib = ar._clean_repertoire("Covers,Tribute", "Tom Petty")
    assert rep == "Covers,Tribute" and trib == "Tom Petty"


def test_tribute_with_no_name_is_refused():
    with pytest.raises(HTTPException) as e:
        ar._clean_repertoire("Tribute", "")
    assert e.value.status_code == 400
    assert "tribute" in e.value.detail.lower()


def test_tribute_with_only_whitespace_is_refused():
    """`"   "` is the blank an artist actually produces, by tabbing
    through the box."""
    with pytest.raises(HTTPException):
        ar._clean_repertoire("Tribute", "   ")


def test_a_repertoire_without_tribute_needs_no_name():
    rep, trib = ar._clean_repertoire("Covers,Originals", None)
    assert rep == "Covers,Originals"


def test_unticking_tribute_still_clears_the_name_rather_than_refusing():
    """The older rule has to survive the new one: an act that ticks
    Tribute, names somebody, then unticks it must not keep the credit --
    and clearing is not an error."""
    rep, trib = ar._clean_repertoire("Covers", "Tom Petty")
    assert rep == "Covers" and trib == "", (
        "unticking Tribute clears the name; it does not raise")


# ── the autosave cases: one field at a time ────────────────────────────
def test_a_name_already_stored_satisfies_a_repertoire_only_save():
    """The editors autosave one field. `repertoire` can arrive with
    Tribute in it while `tribute_to` is absent *because it was set last
    week* -- refusing that would make the page unusable."""
    rep, trib = ar._clean_repertoire(
        "Tribute", None, current_tribute_to="Tom Petty")
    assert rep == "Tribute" and trib is None, (
        "None means 'not supplied' and must stay distinguishable from '' "
        "-- the UPDATE is COALESCE(:x, x)")


def test_clearing_the_name_alone_is_refused_when_tribute_is_still_on():
    """The mirror image, and the one a naive check misses: this request
    does not mention repertoire at all, so the rule has to look at the
    stored row to know Tribute is still ticked."""
    with pytest.raises(HTTPException) as e:
        ar._clean_repertoire(None, "", current_repertoire="Covers,Tribute")
    assert e.value.status_code == 400


def test_clearing_the_name_alone_is_fine_when_tribute_is_not_on():
    rep, trib = ar._clean_repertoire(None, "", current_repertoire="Covers")
    assert rep is None and trib == ""


# ── through the real route ─────────────────────────────────────────────
class _User:
    id = 950


@pytest.fixture
def art_db(db):
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(950, 'a@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name, artist_type, repertoire, "
        "tribute_to) VALUES (95, 950, 'Fridays Past', 'Live Band', "
        "'Covers', '')"))
    db.commit()
    return db


def test_the_update_route_refuses_an_unnamed_tribute(art_db):
    with pytest.raises(HTTPException) as e:
        ar.update_artist(95, {"repertoire": "Covers,Tribute"},
                         user=_User(), db=art_db)
    assert e.value.status_code == 400
    stored = art_db.execute(text(
        "SELECT repertoire FROM artists WHERE id = 95")).scalar()
    assert "Tribute" not in (stored or ""), (
        "a refused save must not have written the repertoire either")


def test_the_update_route_takes_the_pair_together(art_db):
    ar.update_artist(95, {"repertoire": "Covers,Tribute",
                          "tribute_to": "Tom Petty"},
                     user=_User(), db=art_db)
    row = art_db.execute(text(
        "SELECT repertoire, tribute_to FROM artists WHERE id = 95")
    ).mappings().first()
    assert "Tribute" in row["repertoire"] and row["tribute_to"] == "Tom Petty"


def test_the_stored_name_carries_a_later_repertoire_only_save(art_db):
    """Having named somebody, the artist can tick and untick other
    repertoire values without re-typing it."""
    ar.update_artist(95, {"repertoire": "Tribute", "tribute_to": "Tom Petty"},
                     user=_User(), db=art_db)
    ar.update_artist(95, {"repertoire": "Covers,Tribute"},
                     user=_User(), db=art_db)
    row = art_db.execute(text(
        "SELECT repertoire, tribute_to FROM artists WHERE id = 95")
    ).mappings().first()
    assert row["tribute_to"] == "Tom Petty", (
        "the name they typed once must survive a save that does not "
        "mention it")


# ── the venue side: it reads the name, it never asks for one ───────────
def test_the_display_text_folds_in_the_credit():
    f = gig_pay.repertoire_text_with_tribute
    assert f("Covers,Tribute", "Tom Petty") == "Covers, Tribute (Tom Petty)"
    assert f("Tribute", "Fleetwood Mac") == "Tribute (Fleetwood Mac)"


def test_the_display_text_degrades_rather_than_breaking():
    """Rows written before the rule, and any future path that bypasses the
    route, still have to render."""
    f = gig_pay.repertoire_text_with_tribute
    assert f("Tribute", "") == "Tribute"
    assert f("Tribute", None) == "Tribute"
    assert f("Covers", "Tom Petty") == "Covers", (
        "a name without Tribute ticked must not be advertised")
    assert f("", "Tom Petty") == ""
    assert f(None, None) == ""


def test_a_booked_gigs_email_names_who_the_tribute_is_to(db):
    """The owner's point, end to end: the venue types nothing and the
    booking email still says who the act is a tribute to."""
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(951, 'b@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name, artist_type, band_formats, "
        "repertoire, tribute_to) VALUES (96, 951, 'Petty Theft', "
        "'Live Band', 'Full Band', 'Covers,Tribute', 'Tom Petty')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(97, 951, 'The Aztec Shawnee Theater')"))
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, status, artist_id, "
        "artist_type, band_formats, repertoire) VALUES "
        "(510, 97, '2026-12-05', 'booked', 96, 'Live Band', 'Full Band', "
        "'Tribute')"))
    db.execute(text(
        "INSERT INTO gig_slots (id, gig_id, slot_number, artist_id, status) "
        "VALUES (610, 510, 1, 96, 'booked')"))
    db.commit()

    out = gig_pay.email_lineup_vars(db, 510, artist_id=96)
    assert "Tribute (Tom Petty)" in out.get("repertoire", ""), (
        "the booking email's Repertoire row must name the tribute: %r" % out)


def test_the_venue_gig_editor_has_no_tribute_box():
    """*"Artist never has to type it again"* -- so the venue is never asked
    in the first place. This pins that: the slot editor carries Tribute as
    a repertoire PILL (a filter) and no free-text field, and a future
    'helpful' box there would quietly become a second source of truth that
    disagrees with the act's own profile."""
    js = (ROOT / "app/static/js/venue.create-gigs.js").read_text()
    code = "\n".join(l for l in js.split("\n")
                     if not l.strip().startswith("//"))
    assert "slot-rep-cb" in code, "the repertoire pills are the filter"
    for banned in ("tribute_to", "tributeTo", "tribute-to"):
        assert banned not in code, (
            "the venue gig editor must not collect a tribute name: found "
            "%r. The booked act's own `tribute_to` is the answer." % banned)


# ── all four editors, pinned ────────────────────────────────────────────
def test_every_artist_facing_editor_refuses_a_blank_name():
    """"Everywhere" was the word. Three editors, each able to forget on its
    own, so each is named here."""
    sign = (ROOT / "app/static/js/signup-new-init.js").read_text()
    assert "Tribute acts need a name" in sign, (
        "signup takes whatever is in the box again")
    assert "showError(" in sign

    edit = (ROOT / "app/static/js/artist.edit.js").read_text()
    assert "function tributeOk()" in edit
    assert "&& tributeOk()" in edit, (
        "artist.edit.js's isValid() must include the tribute name, or an "
        "unnamed tribute autosaves")

    prof = (ROOT / "app/static/js/user-profile.js").read_text()
    assert "Tribute acts need a name" in prof


def test_each_editor_shows_the_message_next_to_the_box():
    """artist.edit.js's existing gate calls `lockPage(true)`, which sets a
    `page-locked` class that NO stylesheet defines -- an invalid state
    there looks exactly like a saved one. So the requirement needs its own
    visible line beside the field, on each page that has the field."""
    assert 'id="tributeToError"' in (
        ROOT / "app/signup-new.html").read_text()
    assert "id=\"tributeToError\"" in (
        ROOT / "app/static/js/artist.edit.js").read_text()
    # The modal uses its own error banner, which is already on screen.
    assert "showArtistModalError" in (
        ROOT / "app/static/js/user-profile.js").read_text()
