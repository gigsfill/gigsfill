"""Deleting a showcase removes all of it, from either end.

2026-11-11, the owner: "i deleted a showcase gig. it's not showing on
calendar, but it is showing on showcases page, not sure why."

Because a showcase is two rows -- the `artist_showcases` record with the
pitch, the share slug and the replies, and the `artist_external_gigs` row
that puts the date on the artist's own calendar -- and each delete button
knew about only its own half. The calendar's left the showcase listed
against a date that no longer existed (the card the owner was looking
at); the Showcases page's left the date on the calendar with nothing
behind it, which is exactly the "booked gig at a venue called TBD" the
rest of this work was about.

Both go through `services/showcase_cleanup` now. The one asymmetry is
deliberate and tested: a CONFIRMED showcase's calendar row is a real gig
at a real address, written there by `announce_venue`, so deleting the
headcount record leaves the gig alone.
"""
import importlib
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
CAL_JS = ROOT / "app/static/js/artist-external-gigs.js"
# 2026-12-01: `shDelete` moved out of `artist-showcases.html` (now a
# redirect) and into the Showcases TAB's script. Same function, same
# dialog, new file.
SHOWCASE_PAGE = ROOT / "app/static/js/artist-showcases-panel.js"


@pytest.fixture(scope="module")
def Session():
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-scdel-{uuid.uuid4().hex[:8]}.db"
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

    yield sessionmaker(bind=create_engine(f"sqlite:///{path}"))
    try:
        path.unlink()
    except OSError:
        pass


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


class U:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"


def mk_artist(db, name="Fridays Past"):
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES (:n, :e, 'x')"),
               {"n": name, "e": f"{uuid.uuid4().hex[:8]}@example.com"})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, :n, 'Thousand Oaks', 'CA')"), {"u": uid, "n": name})
    db.commit()
    aid = db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
    return aid, U(uid)


def mk_showcase_with_gig(db, artist_id, status="gathering", venue="TBD",
                         date="2026-12-02", replies=2):
    db.execute(text(
        "INSERT INTO artist_external_gigs (artist_id, venue_name, venue_city, "
        "venue_state, venue_address, date, start_time, end_time) "
        "VALUES (:a, :v, 'Thousand Oaks', 'CA', '', :d, '19:00', '22:00')"),
        {"a": artist_id, "v": venue, "d": date})
    ext = db.execute(text("SELECT id FROM artist_external_gigs "
                          "ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text(
        "INSERT INTO artist_showcases (artist_id, slug, title, city, state, "
        "external_gig_id, status) VALUES (:a, :s, 'Showcase', 'Thousand Oaks', "
        "'CA', :e, :st)"),
        {"a": artist_id, "s": uuid.uuid4().hex[:10], "e": ext, "st": status})
    sc = db.execute(text("SELECT id FROM artist_showcases "
                         "ORDER BY id DESC LIMIT 1")).scalar()
    for i in range(replies):
        db.execute(text(
            "INSERT INTO showcase_rsvps (showcase_id, email, answer, party_size) "
            "VALUES (:s, :e, 'yes', 2)"),
            {"s": sc, "e": f"{uuid.uuid4().hex[:6]}@example.com"})
    db.commit()
    return ext, sc


def gigs(db, artist_id):
    return [r[0] for r in db.execute(
        text("SELECT id FROM artist_external_gigs WHERE artist_id = :a"),
        {"a": artist_id}).all()]


def showcases(db, artist_id):
    return [r[0] for r in db.execute(
        text("SELECT id FROM artist_showcases WHERE artist_id = :a"),
        {"a": artist_id}).all()]


def rsvps(db, showcase_id):
    return db.execute(
        text("SELECT COUNT(*) FROM showcase_rsvps WHERE showcase_id = :s"),
        {"s": showcase_id}).scalar()


# ── the calendar end ──────────────────────────────────────────────────────

def test_deleting_the_gig_deletes_the_showcase(db):
    """The owner's bug, from the end they hit it."""
    a, user = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a)
    from backend.routes import artist_external_gigs as x
    out = x.delete_external_gig(artist_id=a, ext_id=ext, user=user, db=db)
    assert out["showcases_removed"] == 1
    assert showcases(db, a) == []
    assert gigs(db, a) == []


def test_the_replies_go_with_it(db):
    """The page's own copy has always said so -- "they were given for this
    show, so we don't keep them attached to nothing" -- and that has to
    hold whichever button the artist reaches for."""
    a, user = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, replies=3)
    assert rsvps(db, sc) == 3
    from backend.routes import artist_external_gigs as x
    x.delete_external_gig(artist_id=a, ext_id=ext, user=user, db=db)
    assert rsvps(db, sc) == 0


def test_an_ordinary_gig_is_unaffected(db):
    """Most external gigs have no showcase, and the delete must not start
    reporting one."""
    a, user = mk_artist(db)
    db.execute(text(
        "INSERT INTO artist_external_gigs (artist_id, venue_name, venue_city, "
        "venue_state, venue_address, date, start_time, end_time) "
        "VALUES (:a, 'The Deck', 'Thousand Oaks', 'CA', '', '2026-12-09', "
        "'19:00', '22:00')"), {"a": a})
    db.commit()
    ext = db.execute(text("SELECT id FROM artist_external_gigs "
                          "ORDER BY id DESC LIMIT 1")).scalar()
    from backend.routes import artist_external_gigs as x
    out = x.delete_external_gig(artist_id=a, ext_id=ext, user=user, db=db)
    assert out["showcases_removed"] == 0


def test_a_confirmed_showcase_goes_too_from_this_end(db):
    """The date they deleted is the show the replies were given for.
    There is nothing left to hold heads for, confirmed or not -- the
    asymmetry runs the other way (see the Showcases-page tests)."""
    a, user = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, status="confirmed", venue="The Mint")
    from backend.routes import artist_external_gigs as x
    x.delete_external_gig(artist_id=a, ext_id=ext, user=user, db=db)
    assert showcases(db, a) == []


def test_a_missing_gig_still_404s_and_touches_nothing(db):
    """The purge runs after the row count, so a DELETE for a gig that is
    already gone cannot reach into artist_showcases on its way to the
    404 -- which is where an orphaned showcase from the old behavior
    would be sitting."""
    a, user = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, date="2026-12-10")
    db.execute(text("DELETE FROM artist_external_gigs WHERE id = :g"), {"g": ext})
    db.commit()
    from backend.routes import artist_external_gigs as x
    with pytest.raises(HTTPException) as e:
        x.delete_external_gig(artist_id=a, ext_id=ext, user=user, db=db)
    assert e.value.status_code == 404
    assert sc in showcases(db, a)


def test_one_artist_cannot_delete_anothers_showcase(db):
    """`purge_for_external_gig` is correlated on artist_id as well as the
    gig id. check_artist_access guards the route, but the cleanup is the
    thing holding the delete, and it is called from two places."""
    a, _ = mk_artist(db)
    b, _ = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, date="2026-12-11")
    from backend.services import showcase_cleanup
    assert showcase_cleanup.purge_for_external_gig(db, b, ext) == []
    assert sc in showcases(db, a)


# ── the Showcases-page end ────────────────────────────────────────────────

def test_deleting_the_showcase_clears_the_calendar_date(db):
    """The mirror bug: the date stayed, now with nothing behind it, so it
    read as an ordinary gig at a venue called "TBD"."""
    a, user = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, date="2026-12-12")
    from backend.routes import showcases as sh
    out = sh.delete_showcase(showcase_id=sc, user=user, db=db)
    assert out["external_gig_removed"] == ext
    assert gigs(db, a) == []
    assert showcases(db, a) == []


def test_a_confirmed_showcase_leaves_the_gig_alone(db):
    """`announce_venue` writes a real room and street onto that row, so it
    has stopped being scaffolding. Deleting the headcount record must not
    take a gig the artist is playing off their calendar."""
    a, user = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, status="confirmed", venue="The Mint",
                                   date="2026-12-13")
    from backend.routes import showcases as sh
    out = sh.delete_showcase(showcase_id=sc, user=user, db=db)
    assert out["external_gig_removed"] is None
    assert ext in gigs(db, a)
    assert showcases(db, a) == []


def test_a_showcase_with_no_date_has_no_row_to_delete(db):
    """"Early July" showcases never made a calendar row, and the delete
    must not go looking for one."""
    a, user = mk_artist(db)
    db.execute(text(
        "INSERT INTO artist_showcases (artist_id, slug, title, city, state, "
        "window_text, status) VALUES (:a, :s, 'Showcase', 'Thousand Oaks', "
        "'CA', 'early July', 'gathering')"),
        {"a": a, "s": uuid.uuid4().hex[:10]})
    db.commit()
    sc = db.execute(text("SELECT id FROM artist_showcases "
                         "ORDER BY id DESC LIMIT 1")).scalar()
    from backend.routes import showcases as sh
    assert sh.delete_showcase(showcase_id=sc, user=user,
                              db=db)["external_gig_removed"] is None
    assert showcases(db, a) == []


def test_it_still_refuses_somebody_elses_showcase(db):
    a, _ = mk_artist(db)
    b, other = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, date="2026-12-14")
    from backend.routes import showcases as sh
    with pytest.raises(HTTPException) as e:
        sh.delete_showcase(showcase_id=sc, user=other, db=db)
    assert e.value.status_code == 404
    assert sc in showcases(db, a)
    assert ext in gigs(db, a)


def test_the_hold_delete_is_scoped_to_the_artist_too(db):
    """`external_gig_id` is just an integer on the showcase row, and both
    DELETEs in the cleanup carry `artist_id` for the same reason: a
    showcase pointing -- by bad data or by a crafted write -- at someone
    else's gig must not be able to delete it."""
    a, _ = mk_artist(db)
    b, _ = mk_artist(db)
    ext, sc = mk_showcase_with_gig(db, a, date="2026-12-15")
    mk_showcase_with_gig(db, b, date="2026-12-15")
    # b's showcase now points at a's gig.
    db.execute(text("UPDATE artist_showcases SET external_gig_id = :g "
                    "WHERE artist_id = :b"), {"g": ext, "b": b})
    db.commit()
    row = db.execute(text("SELECT * FROM artist_showcases WHERE artist_id = :b"),
                     {"b": b}).mappings().first()
    from backend.services import showcase_cleanup
    showcase_cleanup.purge_showcase(db, b, row)
    db.commit()
    assert ext in gigs(db, a), "it deleted another artist's gig"


# ── what the artist is told before it happens ─────────────────────────────

def test_the_calendar_confirmation_says_the_replies_go(db):
    """The replies came from the artist's own list. A button that quietly
    throws them away is worse than the orphaned card this fixes."""
    src = CAL_JS.read_text()
    fn = src[src.index("function _confirmDelete("):]
    fn = fn[:fn.index("// Backdrop click closes")]
    assert "_scByGig[_id]" in fn
    assert "Delete This Showcase?" in fn
    assert "replies go" in fn and "the 1 reply goes" in fn
    # ...and an ordinary gig keeps the plain wording.
    assert "Remove this external gig from your calendar?" in fn


def _sh_delete(src):
    """`shDelete`'s body, anchored WITHOUT the function keyword.

    It became `async function` on 2026-12-01 (it asks the server who is
    waiting on the night before it opens the dialog) and this anchor was
    `window.shDelete = function`, so the test failed claiming the handler
    had been removed. CLAUDE.md names this exact trap for a leading
    `async`; here it sits after the `=`. Anchor on the NAME.
    """
    at = src.index("window.shDelete")
    fn = src[at:]
    return fn[:fn.index("// \u2500\u2500 where \"Back to my calendar\"")]


def test_the_showcase_page_confirmation_says_the_date_goes():
    src = SHOWCASE_PAGE.read_text()
    fn = _sh_delete(src)
    assert "The date comes off your calendar too." in fn
    # Confirmed: the gig stays, and it says that instead.
    assert 'row.status === "confirmed"' in fn
    assert "The gig itself stays on your calendar." in fn


def test_the_showcase_page_warns_when_a_room_is_waiting():
    """The owner, 2026-12-01: *"if offer is out to venue or venue agreed
    to it, we need to alert artist with a popup ... if they click delete
    again, remove it completely and alert the venue also."*

    The sentence lives in `showcase-actions.js` -- the only script both
    delete doors' pages load -- and the two dialogs are driven for real in
    `tests/js/deleting_a_showcase_names_the_venue.js`. What is asserted
    here is that this door CONSULTS it, because a door that builds its own
    sentence is how the calendar and this page drifted apart on 11-11.
    """
    fn = _sh_delete(SHOWCASE_PAGE.read_text())
    assert "GfShowcase.deleteImpact(" in fn, (
        "this door never asks who is waiting on the night")
    assert "GfShowcase.deleteWarningHtml(" in fn, (
        "it does not use the shared sentence")
    # The warning goes in the FIRST dialog, not one opened after the
    # artist has already decided.
    assert "var body = warn +" in fn, fn[:200]
    # And a second press is required, rather than the first one deleting.
    assert "Delete anyway" in fn
