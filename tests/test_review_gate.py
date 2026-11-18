"""Only a night that happened can be rated.

2026-11-17, the owner: *"Also, 'Rate Venue' and 'Rate Artist'
buttons/options...Only artists that have completed a gig should be shown the
Rate Venue button, and vice versa. We don't want disgruntled artists who
have not played at a venue posting about how venue won't let them play or
whatever...Put a gate on it, everywhere this button is shown, only allow
artists that have completed a gig successfully should be shown this button.
Same on the Venue side for Rate Artist."*

**Everywhere included the endpoints, not only the buttons.** Both GENERAL
review endpoints (`gig_id IS NULL`) accepted any (venue, artist) pair from
anyone with access to one side: a venue could rate an artist it had just
denied, and an artist could rate a venue it had never played. Both per-gig
endpoints checked the booking but not the date, so either side could rate
the other for a gig next month. Hiding a button leaves the POST open, and
the POST is what writes the star that moves a public average.
"""
import pathlib
import os

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import reviews as rv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VENUE_USER = type("U", (), {"id": 830, "is_admin": "false",
                            "email": "gate-venue@example.com"})()
ARTIST_USER = type("U", (), {"id": 831, "is_admin": "false",
                             "email": "gate-artist@example.com"})()


@pytest.fixture
def seeded(db):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(830, 'V', 'Owner', 'gate-venue@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(831, 'A', 'Owner', 'gate-artist@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (98, 830, 'The Gate')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (98, 831, 'Never Played')"))
    # Both review tables are created lazily by the endpoints
    # (`_ensure_artist_reviews_table` / `_ensure_venue_reviews_table`), so
    # the conftest schema does not carry them. Mirrored here because these
    # tests assert on what was NOT written.
    db.execute(text("""CREATE TABLE IF NOT EXISTS artist_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT, gig_id INTEGER,
        venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL,
        reviewer_user_id INTEGER NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        review_text TEXT DEFAULT '', is_visible INTEGER DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(gig_id, venue_id, artist_id))"""))
    db.execute(text("""CREATE TABLE IF NOT EXISTS venue_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT, gig_id INTEGER,
        venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL,
        reviewer_user_id INTEGER NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        review_text TEXT DEFAULT '', is_visible INTEGER DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(gig_id, venue_id, artist_id))"""))
    db.commit()
    return db


def _gig(db, gig_id, date, slot_status="booked", artist_id=98, venue_id=98):
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status,
                            is_multi_slot, start_time, end_time)
                       VALUES (:g, :v, :d, 200, 'booked', 1, '19:00', '22:00')"""),
               {"g": gig_id, "v": venue_id, "d": date})
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number,
                            start_time, end_time, pay, status, artist_id)
                       VALUES (:s, :g, 1, '19:00', '22:00', 200, :st, :a)"""),
               {"s": gig_id * 10, "g": gig_id, "st": slot_status,
                "a": artist_id})
    db.commit()


# ── the rule ──────────────────────────────────────────────────────────────

def test_a_past_booked_slot_is_a_completed_gig(seeded):
    _gig(seeded, 980, "2026-11-01")
    assert rv.has_completed_gig(seeded, 98, 98) is True


def test_a_future_booking_is_not(seeded):
    """`gigs.status` is 'booked' from the moment it is booked, which is how
    the per-gig endpoint let a venue rate an artist for next month."""
    _gig(seeded, 981, "2099-01-01")
    assert rv.has_completed_gig(seeded, 98, 98) is False


def test_a_cancelled_slot_is_not(seeded):
    """Every cancel path moves the slot off 'booked', so the slot's own
    status is what says whether this artist played."""
    _gig(seeded, 982, "2026-11-01", slot_status="cancelled")
    assert rv.has_completed_gig(seeded, 98, 98) is False


def test_an_open_slot_on_a_past_gig_is_not(seeded):
    _gig(seeded, 983, "2026-11-01", slot_status="open", artist_id=None)
    assert rv.has_completed_gig(seeded, 98, 98) is False


def test_a_gig_at_another_venue_does_not_count(seeded):
    seeded.execute(text("INSERT OR IGNORE INTO venues (id, user_id, "
                        "venue_name) VALUES (99, 830, 'Somewhere Else')"))
    seeded.commit()
    _gig(seeded, 984, "2026-11-01", venue_id=99)
    assert rv.has_completed_gig(seeded, 98, 98) is False
    assert rv.has_completed_gig(seeded, 99, 98) is True


def test_the_gate_fails_closed(seeded):
    """A gate that cannot read the database has not proved anything."""
    class _Broken:
        def execute(self, *a, **kw):
            raise RuntimeError("db gone")
    assert rv.has_completed_gig(_Broken(), 98, 98) is False


def test_the_eligibility_endpoint_answers_from_the_same_function(seeded):
    out = rv.review_eligibility(venue_id=98, artist_id=98,
                                user=VENUE_USER, db=seeded)
    assert out["eligible"] is False and out["reason"]
    _gig(seeded, 985, "2026-11-01")
    out = rv.review_eligibility(venue_id=98, artist_id=98,
                                user=VENUE_USER, db=seeded)
    assert out["eligible"] is True and out["reason"] is None


# ── the four endpoints ────────────────────────────────────────────────────

def test_an_artist_who_never_played_cannot_rate_the_venue(seeded):
    """The disgruntled-artist case, in the owner's words."""
    with pytest.raises(HTTPException) as e:
        rv.submit_venue_review_general(
            artist_id=98, venue_id=98, data={"rating": 1,
                                             "review_text": "never let me play"},
            user=ARTIST_USER, db=seeded)
    assert e.value.status_code == 400
    assert "played a gig there" in str(e.value.detail)
    assert seeded.execute(
        text("SELECT COUNT(*) FROM venue_reviews")).scalar() == 0


def test_an_artist_who_played_can_rate_the_venue(seeded):
    _gig(seeded, 986, "2026-11-01")
    out = rv.submit_venue_review_general(
        artist_id=98, venue_id=98, data={"rating": 5, "review_text": "great"},
        user=ARTIST_USER, db=seeded)
    assert out["ok"] is True
    assert seeded.execute(
        text("SELECT rating FROM venue_reviews WHERE artist_id = 98")
    ).scalar() == 5


def test_a_venue_cannot_rate_an_artist_who_never_played(seeded):
    """The mirror, and the one that bites a denied request: the Rate Artist
    button rendered on every status except pending and banned."""
    with pytest.raises(HTTPException) as e:
        rv.submit_general_review(
            venue_id=98, artist_id=98, data={"rating": 1, "review_text": "no"},
            user=VENUE_USER, db=seeded)
    assert e.value.status_code == 400
    assert "played a gig at your" in str(e.value.detail)
    assert seeded.execute(
        text("SELECT COUNT(*) FROM artist_reviews")).scalar() == 0


def test_a_venue_can_rate_an_artist_who_played(seeded):
    _gig(seeded, 987, "2026-11-01")
    out = rv.submit_general_review(
        venue_id=98, artist_id=98, data={"rating": 4, "review_text": "good"},
        user=VENUE_USER, db=seeded)
    assert out["ok"] is True
    assert seeded.execute(
        text("SELECT rating FROM artist_reviews WHERE artist_id = 98")
    ).scalar() == 4


def test_neither_side_can_rate_a_gig_that_has_not_happened(seeded):
    """Both per-gig endpoints checked the booking and not the date."""
    _gig(seeded, 988, "2099-06-01")
    with pytest.raises(HTTPException) as e1:
        rv.submit_review(venue_id=98, gig_id=988, data={"rating": 5},
                         user=VENUE_USER, db=seeded)
    assert e1.value.status_code == 400
    with pytest.raises(HTTPException) as e2:
        rv.submit_venue_review_for_gig(artist_id=98, gig_id=988,
                                       data={"rating": 5},
                                       user=ARTIST_USER, db=seeded)
    assert e2.value.status_code == 400
    assert seeded.execute(text("SELECT COUNT(*) FROM artist_reviews")).scalar() == 0
    assert seeded.execute(text("SELECT COUNT(*) FROM venue_reviews")).scalar() == 0


def test_both_per_gig_endpoints_work_once_it_has_happened(seeded):
    _gig(seeded, 989, "2026-11-01")
    assert rv.submit_review(venue_id=98, gig_id=989, data={"rating": 5},
                            user=VENUE_USER, db=seeded)["ok"] is True
    assert rv.submit_venue_review_for_gig(
        artist_id=98, gig_id=989, data={"rating": 5},
        user=ARTIST_USER, db=seeded)["ok"] is True


def test_every_review_write_goes_through_the_gate():
    """A fifth endpoint added later must not quietly skip it. Every POST in
    reviews.py that inserts a review has to name `has_completed_gig`."""
    src = pathlib.Path(ROOT, "backend/routes/reviews.py").read_text()
    # Split on the decorators so each handler is checked on its own.
    chunks = src.split("@router.")
    writers = [c for c in chunks
               if ("INSERT INTO artist_reviews" in c
                   or "INSERT INTO venue_reviews" in c
                   or "INSERT OR REPLACE INTO artist_reviews" in c)]
    # Five: four endpoints and `_submit_venue_review_general`, the shared
    # helper three more routes go through -- one of them on a path that is
    # registered twice, so it is unreachable until someone reorders the
    # file. The helper carries the gate for all of them.
    assert len(writers) == 5, f"expected 5 review writers, found {len(writers)}"
    for c in writers:
        name = c.split("def ")[1].split("(")[0]
        assert "has_completed_gig(" in c, f"{name} writes a review ungated"


def test_the_emailed_review_link_is_already_proof_of_a_played_gig():
    """`review_links.submit_review_via_token` is deliberately NOT gated: the
    scheduler only mints a token for a gig with a booked slot whose end time
    has already passed, so the token itself is the proof. Gating it again
    with a UTC date test could refuse the artist the email just invited."""
    sched = pathlib.Path(ROOT, "backend/scheduler.py").read_text()
    block = sched[sched.index("generate_review_token") - 4000:
                  sched.index("generate_review_token")]
    assert "gs.status = 'booked'" in block
    assert "COALESCE(g.end_time" in block, (
        "the token is minted off the gig's END time having passed")


# ── the buttons ───────────────────────────────────────────────────────────

def test_the_venue_roster_stamps_eligibility_on_every_row_shape():
    """The roster is assembled from three shapes — preferred, banned and
    non-preferred — and a missing flag reads as ineligible, which would have
    hidden the button from exactly the artists who HAVE played and carry no
    preferred row."""
    src = pathlib.Path(ROOT, "backend/routes/preferred_artists.py").read_text()
    fn = src[src.index("def get_preferred_artists_with_gigs"):]
    fn = fn[:fn.index("@router.post")]
    assert 'artist_dict["has_completed_gig"] = artist_dict.get("artist_id") in played' in fn
    assert fn.index("non_pref_rows") < fn.index('"has_completed_gig"'), (
        "the stamp has to come after every row shape is in the list")
    assert "AND g.date < date('now')" in fn


def test_the_artists_venue_list_carries_the_same_flag():
    src = pathlib.Path(ROOT, "backend/routes/artists.py").read_text()
    fn = src[src.index("def get_artist_venues"):]
    assert "from backend.routes.reviews import has_completed_gig as _played" in fn
    assert '_vdata["has_completed_gig"] = bool(_played(db, _vid, artist_id))' in fn


@pytest.mark.parametrize("path,needle", [
    ("app/static/js/my-venues-redesign.js",
     "if (!venue || venue.has_completed_gig !== true) return '';"),
    ("app/static/js/my-artists.js",
     "const _canRate = (artist && artist.has_completed_gig === true)"),
])
def test_the_list_buttons_are_gated(path, needle):
    assert needle in pathlib.Path(ROOT, path).read_text()


def test_no_rate_button_is_rendered_unconditionally():
    """A grep that fails if a Rate button is ever added without a gate on
    the same line or the line above it."""
    for path in ("app/static/js/my-artists.js",
                 "app/static/js/my-venues-redesign.js",
                 "app/static/js/gig-modal.js",
                 "app/static/js/venue.create-gigs.js"):
        lines = pathlib.Path(ROOT, path).read_text().splitlines()
        for i, line in enumerate(lines):
            if "Rate Artist" not in line and "Rate Venue" not in line:
                continue
            stripped = line.strip()
            if stripped.startswith(("<!--", "//", "*", "/*", "--")):
                continue
            # Only lines that CREATE a control. Relabelling a button that is
            # already on screen (after a review is deleted, say) cannot be a
            # gate hole -- it only exists because the gate let it through.
            if "<button" not in line and "createElement('button')" not in line:
                continue
            window = "\n".join(lines[max(0, i - 6):i + 2])
            assert ("has_completed_gig" in window or "isPast" in window
                    or "_canRate" in window or "_gigPast" in window
                    or "//" in line or "/*" in line), (
                f"{path}:{i + 1} renders a rate control with no gate in sight:"
                f"\n{line.strip()[:120]}")


# ── the tokenised review links ────────────────────────────────────────────

def test_a_review_token_is_itself_proof_of_a_completed_gig():
    """2026-11-18 audit. `routes/review_links.py` writes both review tables
    WITHOUT calling `has_completed_gig`, which looks like a hole and is not:
    a token is minted only by the scheduler, only for a slot that is
    `booked`, and only once the gig's end time is at least 12 hours past. The
    token is therefore stronger evidence than the gate -- it names the gig --
    and it is single-use.

    This test exists because the cheap "fix" is to mint tokens earlier (at
    booking, say, so the email can be queued), and that would open the hole
    the gate was added to close."""
    import pathlib
    sched = pathlib.Path("backend/scheduler.py").read_text()
    q = sched[sched.index("from backend.routes.review_links import generate_review_token")]
    # The query the minting loop runs over.
    block = sched[:sched.index(
        "from backend.routes.review_links import generate_review_token")]
    query = block[block.rindex("SELECT DISTINCT"):]
    assert "gs.status = 'booked'" in query, "a booked slot"
    assert "COALESCE(g.end_time" in query and "<= ?" in query, (
        "and the gig has to have ENDED, not merely been booked")

    links = pathlib.Path("backend/routes/review_links.py").read_text()
    assert "used_at" in links, "single use"
    assert "expires_at" in links
    # And nothing else may mint one.
    import subprocess
    out = subprocess.run(["grep", "-rn", "generate_review_token",
                          "backend/"], capture_output=True, text=True).stdout
    callers = {l.split(":")[0] for l in out.splitlines()
               if "def generate_review_token" not in l}
    assert callers <= {"backend/scheduler.py"}, callers
