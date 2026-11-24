"""A venue is hidden until its owner switches it live.

2026-11-23, the owner: *"Master show/hide preference so when new venue is
getting setup, they dont appear anywhere on gigsfill. so they can build
their page, create gigs, get their calendar set, then when comfortable,
the click this setting to Active and their venue goes live on the site.
if Hiden, we need a banner at the top header letting them kmow."* And:
*"i want venue to have complete control to fully setup their account and
calendar, then the switch this setting and they are live to the world."*

**Not `is_test`**, which the owner asked about directly. That flag means
"this venue is not real" and carries three more behaviors: its mail is
redirected to the platform admin (`services/demo_mail`), it can never
have a payment method (`billing_mode`), and it is dropped from analytics.
A venue setting itself up is real -- it needs its mail delivered and its
card accepted -- so reusing that flag would have a venue go live with no
payment method and with its setup emails sitting in the owner's inbox.
Same hiding, different meaning; the two clauses sit side by side.

**The defaults are split on purpose and it is the thing most likely to be
"tidied" wrongly.** The COLUMN defaults to 1, because `_add_columns`
backfills every existing row with the default and a `DEFAULT 0` would
have hidden every venue already on the platform. The MODEL defaults to 0,
because the venues that must start hidden are the new ones. Both creation
paths go through the ORM, so neither can forget.
"""
import types

import pytest
from sqlalchemy import text

from backend.services import gig_visibility as gv
from tests.conftest import create_real_table


def _req():
    """A real `starlette.requests.Request`: slowapi type-checks it."""
    from starlette.requests import Request
    return Request({"type": "http", "method": "PUT",
                    "path": "/api/venues/1", "headers": [],
                    "client": ("127.0.0.1", 0), "query_string": b""})


def _update(*a, **k):
    """`update_venue` past its rate limiter.

    `__wrapped__` is slowapi's own handle on the undecorated function.
    Called directly because the limiter reaches for `request.app.state`,
    which only exists inside a running app -- and a rate limit is not
    what any test in this file is about.
    """
    from backend.routes.venues import update_venue
    return update_venue.__wrapped__(*a, **k)


@pytest.fixture
def venues(db):
    """A live venue and a hidden one, each with one published gig."""
    create_real_table(db, "preferred_artists", "artist_media")
    db.execute(text("""INSERT INTO users (id,first_name,last_name,email,password_hash)
        VALUES (700,'Live','Owner','live@t.test','h'),
               (701,'Hid','Owner','hid@t.test','h'),
               (702,'An','Artist','art@t.test','h')"""))
    # Coordinates, because `/api/venues/public` measures a radius and a
    # venue with no lat/long falls out of the result before any
    # visibility rule is reached -- which made the first draft of the
    # list tests pass on an empty list.
    db.execute(text("""INSERT INTO venues (id,user_id,venue_name,city,state,
                         is_live,latitude,longitude)
        VALUES (700,700,'Open Doors','Bangor','ME',1,44.8012,-68.7778),
               (701,701,'Still Building','Bangor','ME',0,44.8012,-68.7778)"""))
    db.execute(text("""INSERT INTO artists (id,user_id,name,city,state,artist_type)
        VALUES (710,702,'An Act','Bangor','ME','Live Band')"""))
    for vid, gid in ((700, 800), (701, 801)):
        db.execute(text("""INSERT INTO gigs (id,venue_id,date,start_time,end_time,
                             pay,status,artist_type,is_draft)
            VALUES (:g,:v,'2099-09-09','20:00','23:00',300,'open','Live Band',0)"""),
                   {"g": gid, "v": vid})
    db.commit()
    return {"live": 700, "hidden": 701, "live_gig": 800, "hidden_gig": 801,
            "artist": 710, "artist_user": 702,
            "live_user": 700, "hidden_user": 701}


# ── the defaults, which is where this can go badly wrong ────────────────

def test_the_column_defaults_to_live_so_existing_venues_are_not_hidden():
    """`_add_columns` backfills every existing row with the column
    default. A `DEFAULT 0` would have taken every venue on the platform
    off the site on deploy -- unfindable, unbookable, with nothing saying
    why."""
    import re
    src = open("backend/db.py", encoding="utf-8").read()
    src = re.sub(r"(^|[^:])#[^\n]*", r"\1 ", src)
    assert '"is_live INTEGER DEFAULT 1"' in src, (
        "the is_live column must default to 1; a 0 default hides every "
        "venue that already exists")


def test_a_new_venue_starts_hidden(db):
    """The model default, which is what makes "new venues start hidden"
    true without either creation path remembering to say so."""
    from backend.models import Venue
    db.execute(text("""INSERT INTO users (id,first_name,last_name,email,
                         password_hash)
        VALUES (790,'Fresh','Signup','fresh@t.test','h')"""))
    db.commit()
    v = Venue(user_id=790, venue_name="Fresh Signup", city="Bangor",
              state="ME")
    db.add(v)
    db.commit()
    db.refresh(v)
    assert int(v.is_live or 0) == 0, (
        "a venue created through the ORM must start hidden")


def test_both_creation_paths_go_through_the_model():
    """Which is the only reason the model default is enough. A raw
    `INSERT INTO venues` would bypass it and publish a half-built venue,
    so this fails if one appears."""
    import re
    import subprocess
    out = subprocess.run(
        ["grep", "-rn", "INSERT INTO venues", "backend/"],
        capture_output=True, text=True).stdout
    offenders = [l for l in out.splitlines() if l.strip()
                 and "db.py" not in l.split(":")[0]]
    assert not offenders, (
        "a venue is created by raw SQL, which skips the model's is_live "
        "default and would publish it immediately: %s" % offenders)
    for mod in ("backend/routes/auth.py", "backend/routes/venues.py"):
        src = open(mod, encoding="utf-8").read()
        assert re.search(r"Venue\(", src), mod


# ── the gate ────────────────────────────────────────────────────────────

def _visible_gigs(db, uid=None, artist_id=None):
    """Every published gig this user may see, through the real clause."""
    sql = ("SELECT g.id FROM gigs g JOIN venues v ON v.id = g.venue_id "
           "WHERE g.status = 'open' " + gv.venue_live_sql("v"))
    return {r[0] for r in db.execute(text(sql), {"uid": uid}).fetchall()}


def test_a_hidden_venues_gigs_are_invisible_to_an_artist(db, venues):
    seen = _visible_gigs(db, uid=venues["artist_user"])
    assert venues["live_gig"] in seen, seen
    assert venues["hidden_gig"] not in seen, (
        "a venue still setting itself up had its gigs on an artist's "
        "calendar")


def test_and_invisible_to_nobody_in_particular(db, venues):
    """The public city calendar, where `:uid` is NULL."""
    seen = _visible_gigs(db, uid=None)
    assert seen == {venues["live_gig"]}, seen


def test_but_the_venue_sees_its_own(db, venues):
    """*"complete control to fully setup their account and calendar"* --
    which means the venue's own page, calendar and gigs look exactly as
    they will when it goes live."""
    seen = _visible_gigs(db, uid=venues["hidden_user"])
    assert venues["hidden_gig"] in seen, seen


def test_a_secondary_user_of_the_venue_sees_it_too(db, venues):
    """Multi-user venue accounts: the gate uses the same ownership test
    `check_venue_access` does, so the venue's booker is not locked out of
    the page they are building."""
    db.execute(text("""INSERT INTO entity_users (user_id,entity_type,entity_id,role)
        VALUES (702,'venue',701,'member')"""))
    db.commit()
    assert venues["hidden_gig"] in _visible_gigs(db,
                                                 uid=venues["artist_user"])


def test_an_approved_preferred_artist_still_cannot_see_it(db, venues):
    """Narrower than `roster_only_sql` on purpose, in every mode.

    A hand-booking venue hides its dates from STRANGERS while it is open
    for business; a venue still setting itself up is not open to anybody
    yet. **A roster exception was built on 2026-11-23 and taken straight
    back out** -- the owner: *"1 no, if venue is hidden, nobody sees it
    thats the point. then the venue can create draft gigs nobody sees
    until they publish them."* `is_draft` is the per-gig tool for
    building a calendar in private; a hidden venue is the stronger
    statement and takes no exceptions. See
    `test_not_even_a_hand_booking_venues_own_roster` for the mode that
    the exception had been written for.
    """
    db.execute(text("""INSERT INTO preferred_artists (venue_id,artist_id,status)
        VALUES (701,710,'approved')"""))
    db.commit()
    assert venues["hidden_gig"] not in _visible_gigs(
        db, uid=venues["artist_user"])


@pytest.mark.parametrize("stored", [None, 1, "1"])
def test_anything_but_a_stored_zero_reads_as_live(db, venues, stored):
    """`COALESCE(..., 1)` twice over: a row written before the column
    existed reads NULL, and NULL must mean live. Every uncertain case
    resolves to visible, because a venue hidden by accident cannot be
    found and nothing tells anybody why."""
    db.execute(text("UPDATE venues SET is_live = :s WHERE id = 701"),
               {"s": stored})
    db.commit()
    assert gv.venue_is_live(db, venues["hidden"]) is True
    assert venues["hidden_gig"] in _visible_gigs(db,
                                                 uid=venues["artist_user"])


def test_the_python_side_agrees_with_the_sql(db, venues):
    assert gv.venue_is_live(db, venues["live"]) is True
    assert gv.venue_is_live(db, venues["hidden"]) is False


def test_the_gate_falls_open_when_it_cannot_tell(db, venues, monkeypatch):
    """Direction over gate, as everywhere else in this module."""
    class _Boom:
        def execute(self, *a, **k):
            raise RuntimeError("db gone")
    assert gv.venue_is_live(_Boom(), venues["hidden"]) is True
    gv.block_if_venue_hidden(_Boom(), venues["hidden"])      # must not raise
    assert gv.venue_is_live(db, None) is True


# ── the per-venue page ──────────────────────────────────────────────────

def test_a_strangers_request_for_a_hidden_venue_is_a_404(db, venues):
    """404 rather than 403, matching `block_if_draft`: a venue that has
    not gone live should not be confirmable as existing by a stranger
    walking ids."""
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        gv.block_if_venue_hidden(db, venues["hidden"],
                                 user_id=venues["artist_user"])
    assert e.value.status_code == 404
    with pytest.raises(HTTPException):
        gv.block_if_venue_hidden(db, venues["hidden"], user_id=None)


def test_its_own_people_are_let_through(db, venues):
    gv.block_if_venue_hidden(db, venues["hidden"],
                             user_id=venues["hidden_user"])
    gv.block_if_venue_hidden(db, venues["live"],
                             user_id=venues["artist_user"])


# ── the switch ──────────────────────────────────────────────────────────

def test_the_venue_can_switch_itself_live_and_back(db, venues):
    u = types.SimpleNamespace(id=venues["hidden_user"])
    _update(venues["hidden"], {"is_live": True}, _req(), user=u, db=db)
    assert gv.venue_is_live(db, venues["hidden"]) is True
    _update(venues["hidden"], {"is_live": False}, _req(), user=u, db=db)
    assert gv.venue_is_live(db, venues["hidden"]) is False


def test_a_client_that_does_not_send_the_field_cannot_hide_a_venue(db,
                                                                   venues):
    """`COALESCE(:is_live, is_live)`. An older page saving the venue's
    address must not take it off the site."""
    _update(venues["live"], {"venue_name": "Open Doors"}, _req(),
                 user=types.SimpleNamespace(id=venues["live_user"]), db=db)
    assert gv.venue_is_live(db, venues["live"]) is True


@pytest.mark.parametrize("sent,expected", [
    (True, True), ("true", True), ("1", True), (1, True), ("on", True),
    (False, False), ("false", False), ("0", False), (0, False), ("", False),
])
def test_the_flag_is_read_the_way_a_checkbox_sends_it(db, venues, sent,
                                                       expected):
    """`"false"` is a truthy STRING in Python -- the `is_admin` bug
    CLAUDE.md records shipping once already. So the reader is explicit
    rather than `bool(v)`."""
    _update(venues["hidden"], {"is_live": sent}, _req(),
                 user=types.SimpleNamespace(id=venues["hidden_user"]), db=db)
    assert gv.venue_is_live(db, venues["hidden"]) is expected


# ── and the venue is told ───────────────────────────────────────────────

def test_the_page_carries_a_banner_and_a_way_to_switch_it_on():
    """*"if Hiden, we need a banner at the top header letting them kmow."*
    Not dismissible: a venue nobody can see has one thing worse than
    being invisible, which is not knowing it."""
    html = open("app/venue-create-gigs.html", encoding="utf-8").read()
    assert 'id="venueHiddenBanner"' in html
    assert 'id="venue_is_live"' in html
    assert "saveVenueIsLive()" in html
    assert "no artist can see it yet" in html
    i_hidden = html.index('id="venueHiddenBanner"')
    i_draft = html.index('id="venueDraftBanner"')
    assert i_hidden < i_draft, (
        "the hidden banner belongs above the draft one: a venue that is "
        "not live has no published calendar in any sense that matters")
    js = open("app/static/js/venue-create-gigs-init.js",
              encoding="utf-8").read()
    assert "window.saveVenueIsLive = saveVenueIsLive;" in js
    assert "_paintHiddenBanner" in js


def test_the_banner_is_hidden_for_a_live_venue_and_shown_for_a_hidden_one():
    """Driven, because the prefill is where an `undefined` payload field
    would silently show every venue the alarming version."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/the_hidden_venue_banner.js"],
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ── a booked artist keeps the night it is playing ───────────────────────
#
# 2026-11-23, the owner: *"confirm what happens if venue has booked gigs
# but then hides their site ... maybe booked gigs still show and a pop
# comes up alerting venue user, your site is hidden but the following gigs
# still show up since the booked artists are booked and planning on
# playing these nights."*

def _visible_with_gigs(db, uid=None):
    """The clause as the gig lists use it -- with the gig table in scope,
    which is what enables the booked-artist exception."""
    sql = ("SELECT g.id FROM gigs g JOIN venues v ON v.id = g.venue_id "
           "WHERE g.status IN ('open','booked') "
           + gv.venue_live_sql("v", alias="g"))
    return {r[0] for r in db.execute(text(sql), {"uid": uid}).fetchall()}


@pytest.mark.parametrize("slot_status", [
    "booked", "pending_contract", "awaiting_venue_contract",
    "pending_venue_approval",
])
def test_an_artist_booked_on_the_night_still_sees_it(db, venues,
                                                     slot_status):
    """A venue may stop advertising; it cannot un-tell somebody they are
    playing. Every in-flight booking state counts -- each one has an
    artist waiting on it.
    """
    db.execute(text("""INSERT INTO gig_slots (id,gig_id,slot_number,
                         start_time,end_time,pay,status,artist_type,artist_id)
        VALUES (8010,:g,1,'20:00','23:00',300,:st,'Live Band',710)"""),
               {"g": venues["hidden_gig"], "st": slot_status})
    db.commit()
    seen = _visible_with_gigs(db, uid=venues["artist_user"])
    assert venues["hidden_gig"] in seen, (
        "a %s artist lost a night it is planning to play: %s"
        % (slot_status, seen))


def test_a_single_slot_booking_counts_too(db, venues):
    """Single-slot gigs carry the artist on the GIG and multi-slot ones
    per slot (CLAUDE.md). Checking one shape would drop half the
    bookings this clause exists to protect."""
    db.execute(text("UPDATE gigs SET artist_id = 710, status = 'booked' "
                    "WHERE id = :g"), {"g": venues["hidden_gig"]})
    db.commit()
    assert venues["hidden_gig"] in _visible_with_gigs(
        db, uid=venues["artist_user"])


def test_an_open_night_at_the_same_hidden_venue_stays_hidden(db, venues):
    """The exception is per NIGHT, not per venue: being booked on the 9th
    does not make the hidden venue's other dates visible."""
    db.execute(text("""INSERT INTO gigs (id,venue_id,date,start_time,end_time,
                         pay,status,artist_type,is_draft,artist_id)
        VALUES (802,:v,'2099-10-10','20:00','23:00',300,'booked','Live Band',0,710)"""),
               {"v": venues["hidden"]})
    db.commit()
    seen = _visible_with_gigs(db, uid=venues["artist_user"])
    assert 802 in seen, seen
    assert venues["hidden_gig"] not in seen, (
        "an unbooked night at the hidden venue leaked because the artist "
        "was booked on a DIFFERENT one")


def test_an_artist_merely_available_does_not_get_in(db, venues):
    """Narrower than `roster_only_sql` on purpose. An availability is not
    a commitment either way, so a venue that has not gone live has not
    committed anything to that act."""
    db.execute(text("""INSERT INTO gig_waitlist (gig_id,artist_id,source)
        VALUES (:g,710,'availability')"""), {"g": venues["hidden_gig"]})
    db.commit()
    assert venues["hidden_gig"] not in _visible_with_gigs(
        db, uid=venues["artist_user"])


def test_a_cancelled_slot_does_not_keep_the_night_visible(db, venues):
    """The clause names the in-flight states explicitly rather than
    "not open", so a cancelled or removed slot stops counting."""
    db.execute(text("""INSERT INTO gig_slots (id,gig_id,slot_number,
                         start_time,end_time,pay,status,artist_type,artist_id)
        VALUES (8011,:g,1,'20:00','23:00',300,'cancelled','Live Band',710)"""),
               {"g": venues["hidden_gig"]})
    db.commit()
    assert venues["hidden_gig"] not in _visible_with_gigs(
        db, uid=venues["artist_user"])


def test_the_venue_level_form_has_no_gig_clause(db, venues):
    """A venue LIST has no night to be booked on, so passing no alias
    gives the venue-level rule. Asserted because the alias is optional
    and a caller that forgets it on a GIG query silently loses the
    exception."""
    assert "gig_slots" not in gv.venue_live_sql("v")
    assert "gig_slots" in gv.venue_live_sql("v", alias="g")


def test_both_gig_lists_pass_the_gig_alias():
    """The two artist/public-facing gig queries. Without the alias the
    clause still compiles and still hides -- it just stops letting the
    booked artist through, which is the failure that would reach a real
    musician's calendar."""
    import re
    src = open("backend/routes/gigs.py", encoding="utf-8").read()
    src = re.sub(r"(^|[^:])#[^\n]*", r"\1 ", src)
    calls = re.findall(r"_gv_live\([^)]*\)", src)
    assert len(calls) == 2, calls
    for c in calls:
        assert 'alias="g"' in c, (
            "a gig list applies the live gate without the gig alias, so a "
            "booked artist would lose the night: %s" % c)


# ── every artist-facing surface, not just the gig lists ─────────────────
#
# 2026-11-23, the owner: *"fridays past still sees Wolfe Canyon, so i dont
# think theyre hidden from everyone."* They were not. The gate had gone on
# the two GIG lists and not on the venue LIST -- which is the surface
# "Find Venues" actually reads, so the venue was hidden from the calendar
# and still listed by name.

def test_the_venue_list_hides_it(db, venues):
    """The surface the owner hit. `/api/venues/public` is what Find
    Venues, the venue-name autocomplete and venue discovery all read."""
    import types
    from backend.routes.venues import list_public_venues
    out = list_public_venues.__wrapped__(
        _req(), city="Bangor", state="ME", radius=200, q=None,
        user=types.SimpleNamespace(id=venues["artist_user"]), db=db)
    rows = out if isinstance(out, list) else (out.get("venues") or [])
    names = [r.get("venue_name") for r in rows]
    assert "Open Doors" in names, names
    assert "Still Building" not in names, (
        "a venue that switched itself hidden is still listed: %s" % names)


def test_the_venue_list_hides_it_even_from_its_own_account(db, venues):
    """No owner escape hatch on THIS surface, and the reason is the bug
    that was reported twice.

    The owner's account holds Fridays Past (an artist) AND Wolfe Canyon
    (the venue). An account-level "you own the place" clause answered yes,
    so the venue they had just hidden kept appearing on the artist-facing
    list and the feature looked broken.
    `gig_visibility.roster_only_sql` documents the identical trap: on an
    artist-facing surface the viewer is acting AS an artist, and who their
    account owns elsewhere is not the question.

    Nothing is lost: this endpoint feeds Find Venues and the venue-name
    autocomplete, both artists looking for somebody else's venue. A
    venue's own people reach theirs through `/api/my/venues` and their
    dashboard.
    """
    import types
    from backend.routes.venues import list_public_venues
    out = list_public_venues.__wrapped__(
        _req(), city="Bangor", state="ME", radius=200, q=None,
        user=types.SimpleNamespace(id=venues["hidden_user"]), db=db)
    rows = out if isinstance(out, list) else (out.get("venues") or [])
    names = [r.get("venue_name") for r in rows]
    assert "Still Building" not in names, (
        "the venue's own account still sees it in artist-facing "
        "discovery, which is how this looked broken: %s" % names)
    # The POSITIVE control, in the same test: the live venue is still
    # listed, so this is not passing on an empty result.
    assert "Open Doors" in names, (
        "nothing came back at all, so the assertion above proves "
        "nothing: %s" % names)


def test_the_account_switcher_is_a_different_endpoint():
    """Which is what makes dropping that hatch safe. If the switcher ever
    starts reading `/api/venues/public`, a venue's own people would lose
    the way into a hidden venue -- and this is the check that notices."""
    js = open("app/static/js/user-dropdown.js", encoding="utf-8").read()
    assert "/api/my/venues" in js, (
        "the account switcher no longer reads /api/my/venues")


def test_the_public_profile_is_a_404_for_a_stranger(db, venues):
    """A direct link or a walked id would otherwise show the page the
    list has just stopped listing."""
    import types
    from fastapi import HTTPException
    from backend.routes.venues import get_venue_public
    with pytest.raises(HTTPException) as e:
        get_venue_public.__wrapped__(
            venues["hidden"], _req(), gig_id=None,
            user=types.SimpleNamespace(id=venues["artist_user"]), db=db)
    assert e.value.status_code == 404
    # And anonymously.
    with pytest.raises(HTTPException):
        get_venue_public.__wrapped__(venues["hidden"], _req(), gig_id=None,
                                     user=None, db=db)


def test_the_venue_can_still_preview_its_own_public_page(db, venues):
    """*"complete control to fully setup their account and calendar"* --
    which has to include seeing the page as it will look."""
    import types
    from backend.routes.venues import get_venue_public
    out = get_venue_public.__wrapped__(
        venues["hidden"], _req(), gig_id=None,
        user=types.SimpleNamespace(id=venues["hidden_user"]), db=db)
    assert out, out


def test_no_blast_and_no_digest_goes_out_about_a_hidden_venue():
    """The switch's own copy says *"no email, blast or digest goes out
    about you"*. That promise lives in four queries, and this is what
    keeps the copy honest.

    Source-read because these are sweeps on a raw DBAPI connection with
    no request to drive -- but counted off the EXISTING `is_test` gate,
    so a fifth artist-facing sweep added later shows up as a mismatch
    rather than being silently ungated.
    """
    import re
    sites = {
        "backend/scheduler.py": 2,                 # open-gig + radius blast
        "backend/services/open_gig_digest.py": 2,  # the two digest queries
    }
    for path, expected in sites.items():
        src = open(path, encoding="utf-8").read()
        src = re.sub(r"(^|[^:])#[^\n]*", r"\1 ", src)
        is_test = len(re.findall(r"COALESCE\(v\.is_test,\s*0\)\s*=\s*0", src))
        is_live = len(re.findall(r"COALESCE\(v\.is_live,\s*1\)\s*=\s*1", src))
        assert is_test == expected, (
            "%s: the artist-facing sweep count changed (%d is_test gates); "
            "if a sweep was added it needs the live gate too"
            % (path, is_test))
        assert is_live == expected, (
            "%s: %d of %d artist-facing sweeps carry the live gate -- a "
            "hidden venue is still being advertised by the rest"
            % (path, is_live, expected))


def test_the_sweep_helper_binds_nothing():
    """`venue_live_only_sql` exists because the sweeps run on raw DBAPI
    connections: the viewer-aware form's `:uid` would fail to bind
    there."""
    assert gv.venue_live_only_sql("v") == "AND COALESCE(v.is_live, 1) = 1"
    assert ":uid" not in gv.venue_live_only_sql("v")
    with pytest.raises(ValueError):
        gv.venue_live_only_sql("v; DROP TABLE venues")


# ── the artist calendar asks about the ARTIST, not the account ──────────
#
# 2026-11-23, the owner, twice: *"fridays past still sees wolfe canyon."*
# Their account holds Fridays Past (an artist) AND Wolfe Canyon (the venue
# they had just hidden), so the account-level owner clause answered "yes,
# you own the place" and left six open, unbooked Wolfe Canyon dates on the
# artist calendar. `roster_only_sql` carries the identical pair of modes
# from the day before, about the same account and the same artist.

def _visible_as_artist(db, aid):
    sql = ("SELECT g.id FROM gigs g JOIN venues v ON v.id = g.venue_id "
           "WHERE g.status IN ('open','booked') "
           + gv.venue_live_sql("v", alias="g", aid_param="aid"))
    return {r[0] for r in db.execute(text(sql), {"aid": aid}).fetchall()}


@pytest.fixture
def one_account_both_sides(db, venues):
    """The owner's own shape: one user owning the hidden venue AND an
    artist. The bug is invisible without it, which is why it shipped
    twice."""
    db.execute(text("UPDATE artists SET user_id = :u WHERE id = 710"),
               {"u": venues["hidden_user"]})
    db.commit()
    return venues


def test_the_artist_mode_drops_the_owner_escape_hatch(db,
                                                      one_account_both_sides):
    """On an artist's calendar the viewer is acting AS an artist. Who
    their account owns elsewhere is not the question being asked."""
    w = one_account_both_sides
    seen = _visible_as_artist(db, w["artist"])
    assert w["live_gig"] in seen, seen
    assert w["hidden_gig"] not in seen, (
        "the hidden venue's open date is on the calendar of an artist "
        "that happens to share its account -- the exact report, twice")


def test_the_account_mode_still_keeps_it_for_the_venue_itself(
        db, one_account_both_sides):
    """The other half, and the reason this is two modes rather than one
    change: the venue's countersign modal looks one of its OWN gigs up
    through `GET /api/gigs` without an `artist_id`, and a hidden venue
    must not lose it."""
    w = one_account_both_sides
    sql = ("SELECT g.id FROM gigs g JOIN venues v ON v.id = g.venue_id "
           "WHERE g.status IN ('open','booked') "
           + gv.venue_live_sql("v", alias="g"))
    seen = {r[0] for r in db.execute(text(sql),
                                     {"uid": w["hidden_user"]}).fetchall()}
    assert w["hidden_gig"] in seen, seen


def test_the_artist_mode_still_keeps_a_night_that_artist_is_booked_on(
        db, one_account_both_sides):
    """Dropping the owner hatch must not drop the booked exception with
    it: a venue may stop advertising, not un-tell somebody they play."""
    w = one_account_both_sides
    db.execute(text("""INSERT INTO gig_slots (id,gig_id,slot_number,
                         start_time,end_time,pay,status,artist_type,artist_id)
        VALUES (8020,:g,1,'20:00','23:00',300,'booked','Live Band',710)"""),
               {"g": w["hidden_gig"]})
    db.commit()
    assert w["hidden_gig"] in _visible_as_artist(db, w["artist"])


def test_another_artists_booking_does_not_open_the_door(db,
                                                        one_account_both_sides):
    """Scoped to the asking artist. The first draft's booked clause hopped
    through `artists` by user, which on a shared account would have let
    any of that account's artists in on one booking."""
    w = one_account_both_sides
    db.execute(text("""INSERT INTO artists (id,user_id,name,city,state,artist_type)
        VALUES (711,702,'Someone Else','Bangor','ME','Live Band')"""))
    db.execute(text("""INSERT INTO gig_slots (id,gig_id,slot_number,
                         start_time,end_time,pay,status,artist_type,artist_id)
        VALUES (8021,:g,1,'20:00','23:00',300,'booked','Live Band',711)"""),
               {"g": w["hidden_gig"]})
    db.commit()
    assert w["hidden_gig"] not in _visible_as_artist(db, w["artist"])
    assert w["hidden_gig"] in _visible_as_artist(db, 711)


def test_the_artist_calendar_really_uses_the_artist_mode():
    """`list_gigs` computes `_aid` from `?artist_id=` and must hand it to
    BOTH visibility clauses. The roster one already did; the live one did
    not, which is the whole bug."""
    import re
    src = open("backend/routes/gigs.py", encoding="utf-8").read()
    src = re.sub(r"(^|[^:])#[^\n]*", r"\1 ", src)
    m = re.search(r"_gv_live\((.*?)\)\s*\+", src, re.S)
    assert m, "the live clause call in list_gigs could not be found"
    assert 'aid_param=("aid" if _aid else None)' in m.group(1), (
        "the artist calendar applies the live gate at ACCOUNT level, so "
        "an account that owns both an artist and a hidden venue sees it: "
        + m.group(1))


def test_the_real_calendar_endpoint_hides_it(db, one_account_both_sides):
    """Driven through `list_gigs`, because the clause-level tests above
    pass whichever mode the endpoint actually asks for -- and asking for
    the wrong one is the bug. A source check alone would miss a refactor
    of the call shape.
    """
    from starlette.requests import Request
    w = one_account_both_sides
    from backend.routes.gigs import list_gigs

    def _req_qs(qs):
        return Request({"type": "http", "method": "GET", "path": "/gigs",
                        "headers": [], "client": ("127.0.0.1", 0),
                        "query_string": qs})

    u = types.SimpleNamespace(id=w["hidden_user"])
    out = list_gigs(_req_qs(b"artist_id=710"), artist_id=w["artist"],
                    user=u, db=db)
    rows = out if isinstance(out, list) else (out.get("gigs") or [])
    ids = {r.get("id") for r in rows}
    assert w["live_gig"] in ids, (
        "nothing came back at all, so this proves nothing: %s" % sorted(ids))
    assert w["hidden_gig"] not in ids, (
        "the hidden venue's open date is on the artist calendar of an "
        "artist sharing its account: %s" % sorted(ids))

    # And the venue's own account-level lookup still finds it.
    out2 = list_gigs(_req_qs(b""), artist_id=None, user=u, db=db)
    rows2 = out2 if isinstance(out2, list) else (out2.get("gigs") or [])
    assert w["hidden_gig"] in {r.get("id") for r in rows2}


# ── the anonymous per-gig and per-slug doors ────────────────────────────
#
# Found auditing the switch after the owner reported a hidden venue twice.
# The LISTS were gated; these were not, so a direct id or a shared link
# still returned a hidden venue. The sitemap is the worst of them: it is
# the one form of exposure flipping the toggle back cannot undo.

def test_a_direct_gig_id_does_not_return_a_hidden_venues_slots(db, venues):
    from fastapi import HTTPException
    from backend.routes.gigs import get_gig_slots_public
    with pytest.raises(HTTPException) as e:
        get_gig_slots_public.__wrapped__(venues["hidden_gig"], _req(), db=db)
    assert e.value.status_code == 404
    # The live venue's still works, so this is not passing on a crash.
    out = get_gig_slots_public.__wrapped__(venues["live_gig"], _req(), db=db)
    assert out is not None


def test_a_hidden_venues_flyer_is_not_public(db, venues):
    """`get_public_flyer`'s own comment makes the argument one level
    down: *"A flyer for an unannounced date is the date, announced."*"""
    from fastapi import HTTPException
    from backend.routes.gigs import get_public_flyer
    with pytest.raises(HTTPException) as e:
        get_public_flyer(venues["hidden_gig"], db=db)
    assert e.value.status_code == 404


def test_the_sitemap_does_not_publish_a_hidden_venue(db, venues):
    """The worst of the leaks: a crawler that has the URL keeps it, so
    this is the one exposure the venue cannot take back."""
    from tests.conftest import create_real_table
    create_real_table(db, "vanity_urls")
    db.execute(text("""INSERT INTO vanity_urls (slug,entity_type,entity_id)
        VALUES ('open-doors','venue',:l),('still-building','venue',:h),
               ('an-act','artist',710)"""),
               {"l": venues["live"], "h": venues["hidden"]})
    db.commit()
    from backend.routes.vanity import sitemap_xml
    resp = sitemap_xml(db=db)
    body = bytes(getattr(resp, "body", b"")).decode() or str(resp)
    assert "open-doors" in body, body[:300]
    assert "still-building" not in body, (
        "the sitemap handed a hidden venue's URL to every crawler")
    # An artist slug is untouched -- the filter only has an opinion about
    # rows pointing at a venue.
    assert "an-act" in body, body[:300]


def test_the_vanity_page_of_a_hidden_venue_is_a_404(db, venues):
    """A shareable link outlives any list filter.

    2026-11-24: still 404 to a stranger, but the SHAPE changed on
    purpose -- a branded 404 page rather than a bare `HTTPException`,
    because this is a whole navigation and the resolver's docstring
    already promised a real page for a slug that resolves to nothing
    public. The owner's own view is the test below.
    """
    import types
    from tests.conftest import create_real_table
    create_real_table(db, "vanity_urls")
    db.execute(text("""INSERT INTO vanity_urls (slug,entity_type,entity_id)
        VALUES ('still-building','venue',:h)"""), {"h": venues["hidden"]})
    db.commit()
    from backend.routes.vanity import resolve_vanity
    res = resolve_vanity("still-building", _req(), user=None, db=db)
    assert res.status_code == 404, res.status_code
    body = res.body.decode("utf-8", "replace")
    # And it must not name the venue it just withheld.
    assert "Still Building" not in body, body[:400]


def test_the_hidden_venues_own_team_can_open_its_vanity_page(db, venues):
    """2026-11-24, the owner: *"the user is building their page, they
    need to see this page, so can we create a fake link that only they
    can see?"*

    This is that link -- their real public URL, answering only them. The
    previous version of the resolver carried the comment *"No owner
    exemption: this route reads no session, and the venue previews its
    own page from inside the app"*, and the second half was false:
    `applyVanityToLinks` upgrades the Venue Profile button's href to the
    vanity URL, so the venue's own preview came through here and got a
    bare 404.
    """
    import types
    from tests.conftest import create_real_table
    create_real_table(db, "vanity_urls")
    db.execute(text("""INSERT INTO vanity_urls (slug,entity_type,entity_id)
        VALUES ('still-building','venue',:h)"""), {"h": venues["hidden"]})
    db.commit()
    from backend.routes.vanity import resolve_vanity
    res = resolve_vanity("still-building", _req(),
                         user=types.SimpleNamespace(id=venues["hidden_user"]),
                         db=db)
    assert res.status_code == 200, res.status_code
    assert "Still Building" in res.body.decode("utf-8", "replace")


def test_every_anonymous_per_gig_endpoint_carries_the_gate():
    """A registry, because the defect here is an OMISSION. These are the
    anonymous endpoints that take a `gig_id` and return venue-identifying
    data; each one is a direct link that bypasses every list."""
    import inspect
    import backend.routes.gigs as G
    for name in ("get_gig_slots_public", "get_public_flyer"):
        fn = getattr(G, name)
        src = inspect.getsource(getattr(fn, "__wrapped__", fn))
        assert "block_gig_if_venue_hidden" in src, (
            "%s is anonymous, takes a gig id and returns the venue's "
            "name -- it needs the live gate" % name)


# ── hidden takes NO exceptions, and one was briefly built ───────────────
#
# 2026-11-23, in order. Asked whether a hidden hand-booking venue should
# be able to collect availability from the artists it picks from, the
# owner first said **"1 yes"**, and then, the same day:
#
#   *"1 no, if venue is hidden, nobody sees it thats the point. then the
#   venue can create draft gigs nobody sees until they publish them."*
#
# Which is the better rule, and the reason is already in the codebase:
# `is_draft` is the PER-GIG tool for building a calendar nobody can see,
# with a publish step at the end. A hidden VENUE is the stronger
# statement of the same idea, so it does not need a weaker one carved
# inside it. The branch that existed for a few hours is gone whole --
# these tests exist so it cannot come back by halves, because a
# mode-scoped half-exception is exactly the shape nobody would notice.

@pytest.fixture
def handbooked(db, venues):
    """The hidden venue as a hand-booking one, which is the case the
    removed exception was written for."""
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                    "WHERE id = 701"))
    db.commit()
    return venues


def _approve(db, venue_id=701, artist_id=710, status="approved"):
    db.execute(text("""INSERT INTO preferred_artists (venue_id,artist_id,status)
        VALUES (:v,:a,:s)"""),
               {"v": venue_id, "a": artist_id, "s": status})
    db.commit()


def _public_venue_names(db, uid):
    """`GET /api/venues/public` as this user sees it, through the real
    endpoint -- not a hand-rewritten copy of its query, which is how a
    visibility check lies about the mode it is asking for."""
    import types
    from backend.routes.venues import list_public_venues
    out = list_public_venues.__wrapped__(
        _req(), city="Bangor", state="ME", radius=200, q=None,
        user=types.SimpleNamespace(id=uid), db=db)
    rows = out if isinstance(out, list) else (out.get("venues") or [])
    return [r.get("venue_name") for r in rows]


def test_not_even_a_hand_booking_venues_own_roster(db, handbooked):
    """The mode the exception was built for, pinned shut.

    A hidden `venue_books` venue therefore cannot collect availability,
    and that is deliberate: it publishes its dates when it goes live,
    and drafts let it build the calendar first.
    """
    _approve(db)
    seen = _visible_as_artist(db, handbooked["artist"])
    assert handbooked["hidden_gig"] not in seen, seen
    assert handbooked["live_gig"] in seen, (
        "positive control: the live venue's date must still be there, or "
        "this assertion is passing on an empty result")


def test_nor_at_the_account_level(db, handbooked):
    """`list_public_gigs` and the venue's countersign lookup ask at the
    account level, so both shapes have to agree -- two resolvers
    disagreeing about one venue is the failure this module exists to
    prevent."""
    _approve(db)
    assert handbooked["hidden_gig"] not in _visible_gigs(
        db, uid=handbooked["artist_user"])


def test_the_venue_list_has_no_roster_hatch(db, handbooked):
    """Find Venues, which is where the owner saw this twice."""
    _approve(db)
    names = _public_venue_names(db, uid=handbooked["artist_user"])
    assert "Still Building" not in names, names
    assert "Open Doors" in names, (
        "positive control: the live venue must be in the same answer")


def test_the_live_rule_admits_nothing_but_live_and_booked():
    """Read off the clause itself, so a hatch cannot be added through a
    surface this file does not happen to drive. `preferred_artists` has
    no business in a rule about whether a venue has gone live."""
    for sql in (gv.venue_live_sql("v", alias="g"),
                gv.venue_live_sql("v", alias="g", aid_param="aid"),
                gv.venue_live_sql("v", aid_param="aid"),
                gv.venue_live_only_sql("v")):
        assert "preferred_artists" not in sql, sql
        assert "booking_mode" not in sql, (
            "the live rule must not branch on the booking mode: hidden "
            "means hidden in both of them -- %s" % sql)


def test_the_per_venue_page_still_404s_the_roster(db, handbooked):
    """And the Python gate agrees with the SQL, which is the pairing
    `tests/test_draft_gigs.py` pins for the draft rule."""
    from fastapi import HTTPException
    _approve(db)
    with pytest.raises(HTTPException) as e:
        gv.block_if_venue_hidden(db, 701,
                                 user_id=handbooked["artist_user"])
    assert e.value.status_code == 404


def test_the_sweeps_still_say_nothing_about_a_hidden_venue():
    """`venue_live_only_sql` is the rule with no viewer, and there is
    nothing left for it to make an exception for. The venue-facing copy
    promises no email, blast or digest goes out about you."""
    sql = gv.venue_live_only_sql("v")
    assert sql.strip() == "AND COALESCE(v.is_live, 1) = 1", sql


def test_the_venues_own_team_still_gets_its_flyer(db, venues):
    """The one thing kept from the reverted work, and it was a real bug
    on its own.

    `/slots/public` and `/flyer/public` passed no viewer at all, so the
    venue's own people got a 404 on their own hidden gig's flyer -- and
    the artist calendar fetches that flyer for every bubble it draws.
    *"Complete control to fully setup"* means the venue sees its own page
    exactly as it will look when live. Both endpoints stay anonymous by
    design; the viewer is optional.
    """
    import types
    from backend.routes.gigs import get_gig_slots_public, get_public_flyer
    me = types.SimpleNamespace(id=venues["hidden_user"])
    get_gig_slots_public.__wrapped__(venues["hidden_gig"], _req(),
                                     user=me, db=db)
    get_public_flyer(venues["hidden_gig"], user=me, db=db)


def test_but_not_a_stranger_who_happens_to_be_logged_in(db, handbooked):
    """Passing the viewer must widen the gate for the venue only. A
    logged-in nobody -- and an approved roster act -- is still a
    stranger to a hidden venue."""
    import types
    from fastapi import HTTPException
    from backend.routes.gigs import get_gig_slots_public, get_public_flyer
    _approve(db)
    for uid in (handbooked["artist_user"], 706):
        if uid == 706:
            db.execute(text("""INSERT INTO users (id,first_name,last_name,
                                 email,password_hash)
                VALUES (706,'Log','Gedin','li@t.test','h')"""))
            db.commit()
        who = types.SimpleNamespace(id=uid)
        with pytest.raises(HTTPException) as e:
            get_gig_slots_public.__wrapped__(handbooked["hidden_gig"],
                                            _req(), user=who, db=db)
        assert e.value.status_code == 404, uid
        with pytest.raises(HTTPException):
            get_public_flyer(handbooked["hidden_gig"], user=who, db=db)


# ── 2026-11-23: "2 no shouldnt happen" -- no booking at a hidden venue ──

def _hold_row(db, gig_id, artist_id=710, token="tok-live", declined=0):
    db.execute(text("""INSERT INTO gig_waitlist
                         (gig_id,artist_id,source,offer_token,offer_declined)
        VALUES (:g,:a,'hold',:t,:d)"""),
               {"g": gig_id, "a": artist_id, "t": token, "d": declined})
    db.commit()


def test_a_hidden_venue_takes_no_booking(db, venues):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        gv.block_booking_if_venue_hidden(db, venues["hidden_gig"])
    assert e.value.status_code == 404, e.value.status_code


def test_a_live_venue_still_does(db, venues):
    """The positive control. A gate that refuses everything passes every
    negative test in this section."""
    gv.block_booking_if_venue_hidden(db, venues["live_gig"])


def test_the_venues_own_pick_still_books(db, venues):
    """The exemption, and the reason this is one shared function. At a
    hand-booking venue that also requires a contract, the hold flow is
    the only way the venue can book anybody -- and it runs through
    `book_with_contract`. Gated without the exemption, a hidden venue
    could not finalize the picks it hid itself to make."""
    _hold_row(db, venues["hidden_gig"])
    gv.block_booking_if_venue_hidden(db, venues["hidden_gig"],
                                     hold_token="tok-live")


def test_a_wrong_token_exempts_nothing(db, venues):
    from fastapi import HTTPException
    _hold_row(db, venues["hidden_gig"])
    with pytest.raises(HTTPException):
        gv.block_booking_if_venue_hidden(db, venues["hidden_gig"],
                                         hold_token="tok-guessed")


def test_a_declined_offer_exempts_nothing(db, venues):
    """Verified rather than trusted, or the parameter is just a bypass."""
    from fastapi import HTTPException
    _hold_row(db, venues["hidden_gig"], declined=1)
    with pytest.raises(HTTPException):
        gv.block_booking_if_venue_hidden(db, venues["hidden_gig"],
                                         hold_token="tok-live")


def test_a_token_for_another_gig_exempts_nothing(db, venues):
    """The offer is per gig. A venue's pick on one night is not a licence
    to book a different one."""
    from fastapi import HTTPException
    _hold_row(db, venues["live_gig"])
    with pytest.raises(HTTPException):
        gv.block_booking_if_venue_hidden(db, venues["hidden_gig"],
                                         hold_token="tok-live")


def test_a_token_for_another_artist_exempts_nothing(db, venues):
    """`artist_id` narrows it to "the venue invited THIS act", which is
    what a caller asking about authorization needs."""
    from fastapi import HTTPException
    db.execute(text("""INSERT INTO artists (id,user_id,name,city,state,
                         artist_type)
        VALUES (711,702,'Other Act','Bangor','ME','Live Band')"""))
    db.commit()
    _hold_row(db, venues["hidden_gig"], artist_id=711)
    with pytest.raises(HTTPException):
        gv.block_booking_if_venue_hidden(db, venues["hidden_gig"],
                                         hold_token="tok-live",
                                         artist_id=710)


def test_the_gate_falls_open_on_a_gig_it_cannot_find(db):
    """Deliberate, like every other gate in this module: a gig that
    cannot be read must not turn the booking path into an outage."""
    gv.block_booking_if_venue_hidden(db, 99999)


GATED_DOORS = [
    ("backend/routes/gigs.py", "book_gig"),
    ("backend/routes/gigs.py", "book_slot"),
    ("backend/routes/contracts.py", "book_with_contract"),
]


def _py_fn(path, name):
    """One route function, sliced to the next top-level `def`/decorator.

    Not a fixed window: CLAUDE.md records both halves of that trap, and
    the one that passes on a NEIGHBOUR's code is the half that does not
    announce itself.
    """
    import re
    src = open(path, encoding="utf-8").read()
    m = re.search(r"^def %s\(" % re.escape(name), src, re.M)
    assert m, "not found: %s in %s" % (name, path)
    at = m.start()
    nxt = re.search(r"^(@router|def )", src[at + 10:], re.M)
    return src[at: at + 10 + nxt.start()] if nxt else src[at:]


@pytest.mark.parametrize("path,name", GATED_DOORS)
def test_every_booking_door_carries_the_gate(path, name):
    """All three, and the third is the one CLAUDE.md records as having
    been missed before by exactly this kind of gate."""
    fn = _py_fn(path, name)
    assert "block_booking_if_venue_hidden(db, gig_id" in fn, (
        "%s can still book at a venue that has not gone live" % name)


@pytest.mark.parametrize("path,name", GATED_DOORS)
def test_the_mode_gate_answers_first(path, name):
    """Order, not just presence. A hand-booking venue's approved artist
    legitimately SEES a hidden venue's dates, so a POST from one has to
    meet `block_direct_booking`'s answer in the venue's own terms --
    *"mark yourself available and the venue will be in touch"* -- not a
    bare "Gig not found"."""
    fn = _py_fn(path, name)
    assert fn.index("block_direct_booking(db, gig_id") < fn.index(
        "block_booking_if_venue_hidden(db, gig_id"), (
        "%s answers 404 before it answers the hand-booking 409" % name)


def test_the_contract_door_passes_the_hold_token():
    """The only one of the three that can carry one -- and the one path a
    hidden hand-booking venue uses to book the act it picked."""
    fn = _py_fn("backend/routes/contracts.py", "book_with_contract")
    assert ("block_booking_if_venue_hidden(db, gig_id, hold_token=hold_token)"
            in fn)
    assert fn.index("hold_token = data.get(") < fn.index(
        "block_booking_if_venue_hidden"), "the token must be read first"


def test_hold_accept_is_deliberately_not_gated():
    """There the token IS the request, so there is nothing left to
    authorize -- and gating it would stop a hidden venue booking the act
    it just picked. Pinned so "the fourth door is missing a gate" does
    not get fixed into a regression."""
    fn = _py_fn("backend/routes/gigs.py", "hold_accept_slot")
    assert "block_booking_if_venue_hidden" not in fn


def test_the_go_live_link_is_a_real_link_not_a_tab_switch():
    """2026-11-24, the owner: *"make the 'Make my venue live' an actual
    link that takes the user to the settings page if clicked."*

    It was a `<button>` calling the global `switchTab`, and that had just
    become blockable: `venue.contracts.js` overrides `window.switchTab`
    and refuses it while the Contract Settings contact is incomplete. So a
    hidden venue with contracts switched on could not reach the switch
    that makes it live. A navigation is not a tab switch, so a real
    `<a href>` cannot be held by that guard.
    """
    import io
    import os
    import re

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    page = io.open(os.path.join(root, "app", "venue-create-gigs.html"),
                   encoding="utf-8").read()
    i = page.index('id="venueGoLiveLink"')
    tag_start = page.rindex("<", 0, i)
    tag = page[tag_start:page.index(">", i) + 1]
    assert tag.startswith("<a "), (
        "the go-live control is not an anchor: %s" % tag[:120])
    assert "href=" in tag, tag[:160]

    # `?tab=`, not `#hash`: there is no hash handling anywhere on this page.
    m = re.search(r'href="([^"]+)"', tag)
    assert "tab=emailcenter" in m.group(1), m.group(1)
    assert "#" not in m.group(1), (
        "a hash fragment is inert here; the convention is ?tab=")

    js = io.open(os.path.join(root, "app", "static", "js",
                              "venue-create-gigs-init.js"), encoding="utf-8").read()
    # The href must be stamped with the venue, or the destination bounces.
    assert "_stampVenueGoLiveLink" in js
    assert "tab=emailcenter" in js
    # ...and no click handler should be calling switchTab for it any more.
    assert "t.id !== 'venueGoLiveLink'" not in js, (
        "the old click handler is back; it routes through the guarded "
        "switchTab and can be refused")


def test_the_go_live_link_is_stamped_on_every_reveal():
    """The banner is revealed from three places. A stamp wired to only one
    of them is a link that bounces from the other two."""
    import io
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = io.open(os.path.join(root, "app", "static", "js",
                              "venue-create-gigs-init.js"), encoding="utf-8").read()
    i = js.index("function _paintHiddenBanner(")
    stanza = js[i:i + 900]
    assert "_stampVenueGoLiveLink" in stanza, stanza[:400]
