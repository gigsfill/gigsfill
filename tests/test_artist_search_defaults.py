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
    i = src.index("let findVenuesLink = '';")
    block = src[i:i + 900]
    assert "userArtists.length === 1" in block
    assert "userArtists.length > 1" in block


def test_the_search_gigs_section_points_at_it_too():
    """Where the question actually comes up: you searched a city, saw
    three gigs, and want to know who else is in town.

    2026-11-19 followup, the owner: *"change this ... to just a 'Find
    Venues' button, make the button like other buttons on the site."* So
    the explaining sentence is gone and this is the site's own
    `.btn.primary` -- the destination's own heading says what it is for.
    """
    html = BG_HTML.read_text()
    assert "/app/venue-discovery.html" in html
    i = html.index('<a class="btn primary" id="browseVenuesLink"')
    # It belongs with the search results, not somewhere unrelated.
    assert html.index('id="searchResults"') < i
    # The site's button, not a bespoke one.
    assert 'class="btn primary"' in html[i:i + 120]
    assert ">Find Venues</a>" in html[i:i + 220]
    # And the prose it replaced is really gone.
    assert "Browse all venues" not in html
    assert "Looking for a venue that" not in html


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


# ── 4. the links have to carry the artist ─────────────────────────────
#
# 2026-11-19 followup, the owner: *"Find Venues link in dropdown and in
# search gigs brings up a blank page 'No artist selected'."*
#
# `venue-discovery.html` hard-requires `?artist_id=`. CLAUDE.md spells
# this trap out for exactly these pages -- *"Carry venue_id/artist_id
# through, or the page errors out"* -- and both links I added omitted it,
# so the feature I had just made reachable was unusable.
#
# The multi-artist case is not a detail: every Request Preferred on that
# page is sent AS the artist id in the URL, so defaulting between several
# acts would let someone ask on behalf of the wrong band.

DISC_JS = ROOT / "app" / "static" / "js" / "venue.discovery.js"


def test_the_dropdown_link_carries_an_artist_id():
    src = DD_JS.read_text()
    assert "/app/venue-discovery.html?artist_id=" in src
    i = src.index("const _findVenuesHref")
    assert "encodeURIComponent" in src[i:i + 200]


def test_one_artist_gets_a_plain_link():
    src = DD_JS.read_text()
    i = src.index("if (userArtists.length === 1)")
    assert "_findVenuesHref(userArtists[0])" in src[i:i + 250]


def test_several_artists_get_one_entry_each():
    """Not an arbitrary default: the page acts AS whichever artist is in
    the URL."""
    src = DD_JS.read_text()
    i = src.index("} else if (userArtists.length > 1)")
    block = src[i:i + 1200]
    assert "userArtists.map(" in block, "one submenu entry per act"
    assert "_findVenuesHref(it)" in block, "each with its own id"
    assert "gf-dd-sub" in block and "gf-dd-group" in block, \
        "reuses the existing caret/submenu pattern"


def test_a_venue_only_user_still_gets_no_link():
    src = DD_JS.read_text()
    assert "let findVenuesLink = '';" in src


def test_the_search_gigs_link_is_stamped_with_that_page_s_artist():
    html = BG_HTML.read_text()
    js = BG_JS.read_text()
    assert 'id="browseVenuesLink"' in html, "the anchor needs a handle"
    assert "browseVenuesLink" in js
    i = js.index("getElementById('browseVenuesLink')")
    block = js[i:i + 320]
    assert "venue-discovery.html?artist_id=" in block
    assert "encodeURIComponent(artistId)" in block


def test_the_markup_href_is_only_the_no_js_fallback():
    """It must still be a real link if the script never runs, but the
    stamped one is what a browser follows."""
    html = BG_HTML.read_text()
    assert 'href="/app/venue-discovery.html"' in html


# ── 5. the page is not a dead end on its own ──────────────────────────

def test_the_page_resolves_a_single_artist_itself():
    """Every bookmark of this page -- and every link to it until today --
    arrived with no parameter and got an alert plus a redirect."""
    src = DISC_JS.read_text()
    assert 'apiGet("/api/me")' in src
    i = src.index('apiGet("/api/me")')
    block = src[i:i + 500]
    assert "mine.length === 1" in block
    assert "artistId = String(mine[0].id)" in block


def test_it_refuses_to_guess_between_several_acts():
    """The important half. Picking one would send preferred requests as
    the wrong band."""
    src = DISC_JS.read_text()
    i = src.index("mine.length > 1")
    block = src[i:i + 400]
    assert "user-profile.html" in block, "it bails rather than guessing"
    assert "which act" in block.lower(), "and says why"


def test_an_explicit_artist_id_still_wins():
    """Someone with several acts reaches this page through a per-act link,
    so the parameter must take precedence over any fallback."""
    src = DISC_JS.read_text()
    assert 'let artistId = params.get("artist_id");' in src
    assert src.index('params.get("artist_id")') < src.index('apiGet("/api/me")')


def test_a_user_with_no_artist_is_still_turned_away():
    src = DISC_JS.read_text()
    assert 'alert("No artist selected")' in src


def test_the_lookup_failure_does_not_strand_the_page():
    """A dead /api/me must not throw past the guard -- it should fall
    through to the same honest refusal."""
    src = DISC_JS.read_text()
    i = src.index('apiGet("/api/me")')
    assert "catch" in src[i:i + 700]


# ── 6. the venue finder looks like the rest of the site ───────────────
#
# 2026-11-19, the owner: *"the venue-discovery page, let's tighten this
# page up...everything is too big, make it look Availability page, font
# size/colors, section breaks, colors, etc."*
#
# It was not a matter of taste. This page was the ONLY app page loading
# `gigsfill-modern.css`, whose `:root` defines `--color-*` names, while
# every other page loads `gigsfill.css` with `--card` / `--border` /
# `--cyan` / `--text` / `--text-gray`. And the page's own CSS referenced
# a THIRD set -- `--text-primary`, `--accent-cyan`, `--glass-border`,
# `--text-muted` -- defined in neither, so most of its colours fell back
# to browser defaults.

DISCOVERY_CSS_TOKENS = ("--card", "--border", "--cyan", "--text", "--text-gray")
GIGSFILL_CSS = ROOT / "app" / "static" / "css" / "gigsfill.css"
MODERN_CSS = ROOT / "app" / "static" / "css" / "gigsfill-modern.css"


def test_it_loads_the_same_stylesheet_as_the_rest_of_the_app():
    html = DISCOVERY.read_text()
    assert "css/gigsfill.css" in html, "the token set its CSS actually uses"
    assert "css/gigsfill-modern.css" not in html, (
        "that stylesheet defines --color-* names, not the --card/--cyan "
        "tokens this page and every other page style against")


def test_no_rule_references_a_token_that_does_not_exist():
    """The real defect. A CSS var that resolves to nothing fails silently
    -- the text just renders in whatever it inherited."""
    import re as _re

    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    used = set(_re.findall(r"var\((--[a-z0-9-]+)", css))
    defined = set(_re.findall(r"(--[a-z0-9-]+):", GIGSFILL_CSS.read_text()))
    # Tokens defined inline on this page count too.
    defined |= set(_re.findall(r"(--[a-z0-9-]+):", css))
    missing = sorted(used - defined)
    assert not missing, f"these resolve to nothing: {missing}"


def test_the_dead_tokens_are_really_gone():
    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    for dead in ("--text-primary", "--accent-cyan", "--glass-border",
                 "--text-muted"):
        assert f"var({dead}" not in css, dead


def test_it_uses_the_availability_tabs_scale():
    """Matched to the Availability tab: a 1rem uppercase gradient head at
    0.08em, 0.85rem body copy, and the venue name down from 1.25rem."""
    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    assert "font-size: 1rem" in css and "letter-spacing: 0.08em" in css
    assert "text-transform: uppercase" in css
    assert "gradient-title" in css, "the same gradient head the tabs use"
    # The three things the owner called too big.
    assert "font-size: 1.25rem" not in css, "the venue name was 1.25rem"
    assert "font-size: 2rem" not in css, "the stat value was 2rem"
    assert "padding: 60px 20px" not in css, "the empty state was 60px"


def test_the_section_heads_are_real_headings_not_bare_h2s():
    html = DISCOVERY.read_text()
    assert 'class="vd-head gradient-title"' in html
    assert "<h2>Find Venues</h2>" not in html, "the bare h2 was the biggest thing on the page"


def test_the_column_width_survived_the_stylesheet_swap():
    """`.dusk-column` was defined ONLY in gigsfill-modern.css, so swapping
    stylesheets would have silently removed the page's max-width."""
    html = DISCOVERY.read_text()
    assert "dusk-column" not in html.split("<style>")[1].split("</style>")[0] \
        or ".vd-column" in html
    assert 'class="vd-column"' in html
    css = html[html.index("<style>"):html.index("</style>")]
    assert ".vd-column" in css and "max-width" in css


def test_the_classes_the_markup_needs_are_in_the_new_stylesheet():
    """The swap keeps the header, container and buttons only if
    gigsfill.css defines them."""
    css = GIGSFILL_CSS.read_text()
    for cls in (".app-header", ".header-inner", ".header-actions",
                ".container", ".btn"):
        assert cls in css, f"{cls} is missing from gigsfill.css"
