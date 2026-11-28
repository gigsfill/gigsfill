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
    """`review_links.submit_review_via_token` is deliberately NOT gated a
    second time: a token is only minted for a booked slot on a gig that has
    already ended, so the token itself is the proof. Gating the submit again
    with a date test could refuse the artist the email just invited.

    This test is the other side of that bargain -- it asserts the submit
    path stays ungated AND that the thing standing in for the gate really
    exists. The sibling test above owns the minting conditions in detail.
    """
    links = pathlib.Path(ROOT, "backend/routes/review_links.py").read_text()

    # The submit path takes the token as its only evidence.
    submit = links[links.index("def submit_review_via_token("):]
    assert "has_completed_gig" not in submit, (
        "the token IS the proof; re-gating it can refuse a real invite")
    assert "used_at" in submit, "and it is spent on use"

    # ...which is only sound because minting requires a played gig.
    assert "def gig_has_ended" in links
    ended = links[links.index("def gig_has_ended"):]
    ended = ended[:ended.index("\ndef ")]
    assert "platform_now(conn)" in ended, (
        "compared against the platform's clock, not UTC -- gig times are "
        "stored platform-local")
    assert "timedelta(hours=2)" in ended, (
        "a gig with no end time falls back to start + 2h, as the sweep does")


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
    # The same date rule as `reviews.has_completed_gig`, which is what the
    # POST enforces -- but asked of the VENUE's clock, not SQLite's UTC
    # one (2026-11-28). This line used to pin the literal
    # `AND g.date < date('now')`, i.e. it pinned the bug: UTC is hours
    # AHEAD of every US venue, so a night still in progress counted as
    # played. Pin the shape that cannot be wrong instead -- a BOUND date,
    # never one SQL was asked for.
    assert "AND g.date < :today" in fn, "the cutoff is not a bound parameter"
    assert "VenueClock" in fn, "the cutoff is not the venue's own date"
    # Comments stripped first: the fix's own note QUOTES the old
    # `date('now')` to say what it used to ask, and that sentence is
    # worth keeping. Only live code is checked. (A source-text assertion
    # matches prose just as happily as code, which is the other half of
    # why pinning a literal is a poor way to pin a rule.)
    code = "\n".join(ln for ln in fn.split("\n")
                     if not ln.lstrip().startswith("#"))
    assert "date('now')" not in code, "back on the UTC clock"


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
    a token is only ever minted for a slot that is `booked` on a gig that has
    already ENDED. The token is therefore stronger evidence than the gate --
    it names the gig -- and it is single-use.

    This test exists because the cheap "fix" is to mint tokens earlier (at
    booking, say, so the email can be queued), and that would open the hole
    the gate was added to close.

    The guarantee used to be positional -- only `scheduler.py` called
    `generate_review_token`, inside a query that carried both conditions.
    Once the settlement emails had to carry the review ask, that stopped
    scaling: a second and third caller would each have had to re-derive the
    conditions. So `review_links.py` is the ONLY minter now, and the
    conditions live in it. That is a tighter guarantee than before, and
    this test holds it to it.
    """
    import pathlib
    import subprocess

    links = pathlib.Path(ROOT, "backend/routes/review_links.py").read_text()

    # 1. Nothing outside review_links.py may reach the minter.
    out = subprocess.run(["grep", "-rn", "generate_review_token", "backend/"],
                         capture_output=True, text=True, cwd=ROOT).stdout
    callers = {l.split(":")[0] for l in out.splitlines()
               if "def generate_review_token" not in l}
    assert callers <= {"backend/routes/review_links.py"}, callers

    # 2. Inside it, the only paths to the minter are the two pending_*
    #    helpers, and each applies both conditions.
    def _body(name):
        b = links[links.index("def %s(" % name) + 1:]
        return b[:b.index("\ndef ")]

    for fn in ("pending_venue_reviews", "pending_artist_review"):
        body = _body(fn)
        assert "gig_has_ended(conn, gig_id)" in body, f"{fn}: the gig must have ENDED"
    assert "status = 'booked'" in _body("pending_artist_review"), (
        "the artist side is handed an artist_id and must prove the slot")
    assert "gs.status = 'booked'" in _body("pending_venue_reviews"), (
        "the venue side may only walk booked slots")

    # 3. `_url` is the one place that calls the minter, and only those two
    #    helpers call `_url`.
    assert links.count("generate_review_token(") == 2, (
        "the def plus exactly one call, inside _url")
    assert _body("_url").count("generate_review_token(") == 1
    # One def plus exactly two call sites: the two pending_* helpers.
    assert links.count("_url(base_url,") == 3, "only the two pending_* helpers"

    # 4. "Ended" accounts for an overnight gig. `date || ' ' || end_time`
    #    makes a 23:00->01:00 night look like it finished the day before it
    #    started; seven gigs in production have that shape.
    ended = _body("gig_has_ended")
    assert "timedelta(days=1)" in ended and "end <= start" in ended

    # 5. Single use, and it expires.
    assert "used_at" in links
    assert "expires_at" in links

def test_either_side_of_the_pair_may_ask(seeded):
    """The venue page's buttons ask as the venue; the same answer has to be
    readable by the act, because either entity is entitled to know whether it
    may rate the other."""
    _gig(seeded, 986, "2026-11-01")
    assert rv.review_eligibility(venue_id=98, artist_id=98,
                                 user=VENUE_USER, db=seeded)["eligible"] is True
    assert rv.review_eligibility(venue_id=98, artist_id=98,
                                 user=ARTIST_USER, db=seeded)["eligible"] is True


def test_a_stranger_cannot_walk_the_id_space(seeded):
    """2026-11-18 audit. The endpoint took both ids from the query string and
    asked only for a session: any logged-in account could have enumerated
    "did this artist play this venue" across every pair. One bit, but an
    unreviewed past booking is not otherwise public."""
    _gig(seeded, 987, "2026-11-01")
    stranger = type("U", (), {"id": 832, "is_admin": "false",
                              "email": "nobody@example.com"})()
    with pytest.raises(HTTPException) as e:
        rv.review_eligibility(venue_id=98, artist_id=98,
                              user=stranger, db=seeded)
    assert e.value.status_code == 403


def test_a_secondary_user_of_either_entity_may_ask(seeded):
    """`entity_users` rows are the multi-user accounts; the helpers already
    pass for them and this must not be narrower than the page it serves."""
    _gig(seeded, 988, "2026-11-01")
    seeded.execute(text("INSERT OR IGNORE INTO users (id, first_name, "
                        "last_name, email, password_hash, is_admin) VALUES "
                        "(833, 'S', 'Staff', 'staff@example.com', 'x', "
                        "'false')"))
    seeded.execute(text("INSERT INTO entity_users (entity_type, entity_id, "
                        "user_id, role) VALUES ('venue', 98, 833, 'admin')"))
    seeded.commit()
    staff = type("U", (), {"id": 833, "is_admin": "false",
                           "email": "staff@example.com"})()
    assert rv.review_eligibility(venue_id=98, artist_id=98,
                                 user=staff, db=seeded)["eligible"] is True


def test_the_venue_pages_rate_buttons_all_run_through_the_gate():
    """Every Rate Artist button on `venue-create-gigs.html` is built from slot
    data that says nothing about whether the date has passed. Three of the
    four surfaces had no gate of their own; what they share is one call, so
    the gate lives there and this is what keeps a fifth surface from
    skipping it."""
    helper = pathlib.Path(ROOT, "app/static/js/venue-create-gigs-init.js").read_text()
    fn = helper[helper.index("window._checkAndMarkArtistReviewed"):]
    fn = fn[:fn.index("\n};")]
    assert "/api/reviews/eligibility" in fn, (
        "the shared gate must ask the server, not re-compare dates")
    assert "e.eligible === false" in fn and "display = 'none'" in fn, (
        "a definite no has to hide the button")
    # Fails OPEN on an unreadable answer, deliberately: the POST refuses on
    # its own, and a dropped request must not erase Edit Review for a night
    # the venue really did host.
    assert fn.index("eligibility") < fn.index("/artists/"), (
        "ask about eligibility before spending a request on the label")

    for rel in ("app/static/js/venue.create-gigs.js",
                "app/static/js/my-artists.js"):
        src = pathlib.Path(ROOT, rel).read_text()
        built = src.count("_rateArtistBtn'")       # created as an element
        built += src.count("class=\"_rateArtistBtn\"")  # built as HTML
        if not built:
            continue
        assert "_checkAndMarkArtistReviewed" in src, rel


def test_the_gate_is_not_only_the_button():
    """The docstring is the reason the endpoint exists; if a later edit
    deletes the POST-side check and keeps this one, the stars still move."""
    src = pathlib.Path(ROOT, "backend/routes/reviews.py").read_text()
    # Each of the four write paths calls the same function.
    for fn_name in ("def submit_review", "def submit_general_review",
                    "def submit_venue_review", "def submit_venue_review_general"):
        i = src.index(fn_name)
        body = src[i:i + 4000]
        assert "has_completed_gig(" in body, fn_name


def test_the_gate_runs_against_a_real_dom():
    """tests/js/review_gate_dom.js drives the real helper: hidden on no,
    kept on yes, relabelled when a review exists, and left alone when the
    answer cannot be read."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/review_gate_dom.js"],
                         capture_output=True, text=True, timeout=120,
                         cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
