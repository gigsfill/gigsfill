"""Search Gigs starts as the act that is searching, and venues are findable.

2026-11-19, the owner, using the Search Gigs section on
`artist-book-gigs`:

  *"we have defaulted unchecked all options for artist type, lineup,
   styles. I feel like we did this on purpose, but I'm thinking it should
   be the opposite. I think we should auto-select these options based on
   the artist that is logged in and searching. so, i'm a Live Band, Trio
   and Full Band selected, Rock and Pop band, these should be
   pre-selected, since these are the gigs I can actually book."*

  *"Secondly, we don't have a way for artists to find Venues? I've
   created a new venue Aztec Shawnee, and want to ask for preferred
   status, but i can't find the venue anywhere on this page."*

Two findings behind these.

**The unchecked default was not deliberate** -- nothing in the markup or
the code recorded a reason -- and what it produced was worse than "no
filter applied". These filters BLOCK: `applyFilters` returns an empty
calendar reading "Select an Artist Type to see gigs" when no type is
active. A first-time artist met a blank page.

**The venue finder already existed and worked.**
`app/venue-discovery.html` ("Find Venues") reads `/api/venues/public`,
searches by name/city/state, links each card to the venue's public
profile, and carries the request-preferred dialog. It was linked from
NOWHERE, so it may as well not have existed. The Aztec Shawnee Theater
was in the API the whole time.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
BG_JS = ROOT / "app" / "static" / "js" / "artist.book-gigs.js"
BG_HTML = ROOT / "app" / "artist-book-gigs.html"
DD_JS = ROOT / "app" / "static" / "js" / "user-dropdown.js"
DISCOVERY = ROOT / "app" / "venue-discovery.html"
DISCOVERY_JS = ROOT / "app" / "static" / "js" / "venue.discovery.js"


# ── 1. the filters start as the act ───────────────────────────────────

def test_the_pills_are_seeded_from_the_logged_in_artist():
    src = BG_JS.read_text()
    assert "function _seedPillsFromArtist(a)" in src
    i = src.index("function _seedPillsFromArtist(a)")
    fn = src[i:src.index("\n  function _autoPopulatePillsFromGigs", i)]
    # All three axes come from the artist's own record.
    assert "a.artist_type" in fn
    assert "a.band_formats" in fn
    assert "a.styles" in fn
    # And they drive the three pill groups.
    for cls in ("artist-type-filter-toggle", "band-format-filter-toggle",
                "style-filter-toggle"):
        assert cls in fn, cls


def test_it_runs_when_the_artists_own_record_lands():
    """Not on DOMContentLoaded: the pills cannot be seeded before the
    profile they are seeded from has been fetched."""
    src = BG_JS.read_text()
    i = src.index("async function loadArtistData()")
    fn = src[i:src.index("\n  async function", i + 10)]
    assert "_seedPillsFromArtist(artistData)" in fn
    assert fn.index("await apiGet") < fn.index("_seedPillsFromArtist")


def test_it_seeds_once_and_does_not_fight_the_user():
    """A second run would undo the artist's own deselections, and running
    on every search would make the pills un-editable."""
    src = BG_JS.read_text()
    assert "_pillsSeededFromProfile" in src
    i = src.index("function _seedPillsFromArtist(a)")
    fn = src[i:i + 600]
    assert "if (_pillsSeededFromProfile" in fn
    assert "_pillsSeededFromProfile = true" in fn


def test_the_city_search_can_still_widen_it_back():
    """The deliberate interaction. Seeding narrows to this act, but an act
    with Rock+Pop searching a country town would otherwise see a
    permanently empty calendar with no explanation. The existing
    venue/city auto-populate still takes over and shows what is actually
    there."""
    src = BG_JS.read_text()
    assert "_autoPopulatePillsFromGigs(filtered)" in src
    assert "_lastAutoPopKey" in src


def test_a_non_live_band_act_is_not_left_blocked():
    """A DJ has no lineup or style of its own. Seeding those pills to
    "none selected" would hand it the same blank calendar the unchecked
    default caused, so they stay on."""
    src = BG_JS.read_text()
    i = src.index("function _seedPillsFromArtist(a)")
    fn = src[i:src.index("\n  function _autoPopulatePillsFromGigs", i)]
    assert "lineups.length" in fn and ": true" in fn
    assert "styles.length" in fn


def test_an_artist_with_no_type_yet_is_left_alone():
    """Seeding "no type" is exactly the blank page being fixed."""
    src = BG_JS.read_text()
    i = src.index("function _seedPillsFromArtist(a)")
    fn = src[i:i + 700]
    assert "if (!type) return;" in fn


def test_the_blocking_behaviour_this_fixes_is_still_there():
    """Pinning WHY the default mattered: an empty Type set does not mean
    "no filter", it means an empty calendar. If that ever changes, the
    seeding becomes a preference rather than a fix."""
    src = BG_JS.read_text()
    assert "Select an Artist Type to see gigs" in src


# ── 2. the venue finder is reachable ──────────────────────────────────

def test_the_venue_finder_exists_and_does_the_job():
    """Guarding against "build a second one": this page already answers
    the ask."""
    html = DISCOVERY.read_text()
    js = DISCOVERY_JS.read_text()
    assert "Find Venues" in html
    assert "/api/venues/public" in js, "it lists every venue, not just posters"
    assert "preferred/request" in js, "and can ask for preferred status"
    assert "venue-profile.html?venue_id=" in js, "cards link to the profile"
    assert 'id="cityInput"' in html, "searchable by city"


def test_the_header_menu_links_to_it():
    """It was linked from nowhere. One entry reaches all ten pages that
    carry the header."""
    src = DD_JS.read_text()
    assert "/app/venue-discovery.html" in src
    assert "Find Venues" in src


def test_only_someone_with_an_artist_gets_that_link():
    """It is the artist side of preferred status; a venue-only user has
    nothing to ask with."""
    src = DD_JS.read_text()
    i = src.index("const findVenuesLink")
    assert "userArtists.length" in src[i:i + 200]


def test_the_search_gigs_section_points_at_it_too():
    """Where the question actually comes up: you searched a city, saw
    three gigs, and want to know who else is in town."""
    html = BG_HTML.read_text()
    assert "/app/venue-discovery.html" in html
    i = html.index("/app/venue-discovery.html")
    # It belongs with the search results, not somewhere unrelated.
    assert 'id="searchResults"' in html
    assert html.index('id="searchResults"') < i
    assert "preferred" in html[i - 700:i + 400].lower(), \
        "say what the link is FOR, or it reads as a stray nav item"


def test_the_discovery_page_is_not_orphaned_again():
    """The whole failure was a working page nobody could reach. If every
    reference disappears, this says so."""
    refs = []
    for p in ROOT.glob("app/*.html"):
        if p.name == "venue-discovery.html":
            continue
        if "venue-discovery.html" in p.read_text():
            refs.append(p.name)
    for p in ROOT.glob("app/static/js/*.js"):
        if "venue-discovery.html" in p.read_text():
            refs.append(p.name)
    # The comment in venue-edit.html does not count as a link.
    real = [r for r in refs if r != "venue-edit.html"]
    assert real, "nothing links to the venue finder"


# ── 3. test venues are hidden from the finder ─────────────────────────
#
# 2026-11-19, the owner: *"yes, hide Test venues from this venues search.
# they should not be found anywhere except for me."*
#
# `/api/venues/public` was the LAST artist-facing venue list with no
# `is_test` gate, and it had gone unnoticed precisely because nothing
# linked to the page that calls it. Shipping the Find Venues link would
# have put "Venue Demo" next to real venues on the same screen.
#
# The rule is copied from `/api/artists/{id}/venues/played`, not invented:
# admins see everything, a demo venue's own people see their own venue,
# nobody else sees it at all.

from sqlalchemy import text as _sa_text

from backend.routes.venues import list_public_venues

VENUES_PY = ROOT / "backend" / "routes" / "venues.py"


class _U:
    def __init__(self, uid, is_admin="false"):
        self.id = uid
        self.is_admin = is_admin


def _seed_venues(db):
    # `password_hash` is NOT NULL on this schema; `password` alone fails.
    db.execute(_sa_text(
        "INSERT INTO users (id, first_name, last_name, email, password, "
        "                   password_hash, is_admin) "
        "VALUES (7701,'Real','Owner','real@t.test','h','h','false'), "
        "       (7702,'Demo','Owner','demo@t.test','h','h','false'), "
        "       (7703,'Some','Artist','art@t.test','h','h','false')"))
    db.execute(_sa_text(
        "INSERT INTO venues (id, user_id, venue_name, city, state, is_test) "
        "VALUES (7801, 7701, 'Real Room', 'Austin', 'TX', 0), "
        "       (7802, 7702, 'Demo Room', 'Austin', 'TX', 1)"))
    db.commit()


def _names(db, user):
    rows = list_public_venues.__wrapped__(request=None, user=user, db=db)
    return {r["venue_name"] for r in rows}


def test_a_plain_artist_never_sees_a_test_venue(db):
    _seed_venues(db)
    got = _names(db, _U(7703))
    assert "Real Room" in got
    assert "Demo Room" not in got, "a demo venue reached a real artist"


def test_an_anonymous_visitor_never_sees_one(db):
    _seed_venues(db)
    got = _names(db, None)
    assert "Real Room" in got
    assert "Demo Room" not in got


def test_an_admin_sees_everything(db):
    """*"except for me"* -- the owner is an admin."""
    _seed_venues(db)
    got = _names(db, _U(7703, is_admin="true"))
    assert {"Real Room", "Demo Room"} <= got


def test_is_admin_as_the_string_false_is_not_an_admin(db):
    """`is_admin` is TEXT, and the literal 'false' is truthy in Python --
    the bug that shipped once already (CLAUDE.md)."""
    _seed_venues(db)
    assert "Demo Room" not in _names(db, _U(7703, is_admin="false"))
    assert "Demo Room" not in _names(db, _U(7703, is_admin="0"))
    assert "Demo Room" in _names(db, _U(7703, is_admin="1"))


def test_the_demo_venues_own_owner_still_sees_it(db):
    """Otherwise the person running the demo cannot find their own venue."""
    _seed_venues(db)
    assert "Demo Room" in _names(db, _U(7702))


def test_a_secondary_user_on_the_demo_venue_sees_it_too(db):
    """Multi-user accounts: `entity_users` grants access, so the gate has
    to honour it like every other venue gate does."""
    _seed_venues(db)
    db.execute(_sa_text(
        "INSERT INTO entity_users (user_id, entity_type, entity_id, role) "
        "VALUES (7703, 'venue', 7802, 'manager')"))
    db.commit()
    assert "Demo Room" in _names(db, _U(7703))


def test_the_rule_is_copied_not_restated():
    """The same three-part clause as the artist-side venue list. A local
    variant is correct exactly until the real one is tightened -- the
    `flyers.check_venue_access` lesson."""
    src = VENUES_PY.read_text()
    i = src.index("def list_public_venues")
    block = src[i:i + 2600]
    assert ":show_test = 1" in block
    assert "COALESCE(is_test, 0) = 0" in block
    assert "entity_users" in block
    assert "to_admin_bool" in block, "never a bespoke truthiness check"


def test_to_admin_bool_is_imported_at_module_level():
    """It was used before it was imported -- a NameError on the very page
    this change exists to make reachable, and only caught because the
    import was checked rather than assumed."""
    import backend.routes.venues as mod

    assert hasattr(mod, "to_admin_bool")
