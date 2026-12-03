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
import shutil
import subprocess

import pytest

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


def test_the_blocking_behavior_this_fixes_is_still_there():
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


# Austin, TX -- the city these fixtures search. Coordinates are seeded on
# the venues so they fall inside the radius; since 2026-11-19 this
# endpoint filters by distance and a venue with no coordinates is never
# offered (it cannot be placed, so it cannot be said to be nearby).
_AUSTIN = (30.2672, -97.7431)


def _seed_venues(db):
    # `password_hash` is NOT NULL on this schema; `password` alone fails.
    db.execute(_sa_text(
        "INSERT INTO users (id, first_name, last_name, email, password, "
        "                   password_hash, is_admin) "
        "VALUES (7701,'Real','Owner','real@t.test','h','h','false'), "
        "       (7702,'Demo','Owner','demo@t.test','h','h','false'), "
        "       (7703,'Some','Artist','art@t.test','h','h','false')"))
    db.execute(_sa_text(
        "INSERT INTO venues (id, user_id, venue_name, city, state, is_test, "
        "                    latitude, longitude) "
        "VALUES (7801, 7701, 'Real Room', 'Austin', 'TX', 0, :la, :lo), "
        "       (7802, 7702, 'Demo Room', 'Austin', 'TX', 1, :la, :lo)"),
        {"la": _AUSTIN[0], "lo": _AUSTIN[1]})
    db.commit()


def _names(db, user, city="Austin", state="TX", radius=20, q=None):
    rows = list_public_venues.__wrapped__(
        request=None, city=city, state=state, radius=radius, q=q,
        user=user, db=db)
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


def _public_venues_fn():
    """`list_public_venues`, sliced to the next top-level `def`.

    2026-11-23: this was a 7000-character window, and adding a comment to
    the endpoint's WHERE clause pushed the cap past the end of it -- the
    test failed while the cap was still there, which is the fixed-window
    trap CLAUDE.md records (*"fixed windows and def-to-def slices widen or
    truncate silently"*). A window that is too small fails loudly, as it
    did; one that is too large passes on the NEXT function's code, which
    is the half that does not announce itself.
    """
    import re
    src = VENUES_PY.read_text()
    i = src.index("def list_public_venues")
    m = re.search(r"^(@router|def )", src[i + 10:], re.M)
    return src[i: i + 10 + m.start()] if m else src[i:]


def test_the_rule_is_copied_not_restated():
    """The same three-part clause as the artist-side venue list. A local
    variant is correct exactly until the real one is tightened -- the
    `flyers.check_venue_access` lesson."""
    block = _public_venues_fn()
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





# Four tests lived here pinning the per-act SUBMENU on the Find Venues
# entry. The owner removed that design on sight -- *"It should never
# expand to show users' artists like it currently does, this is
# confusing"* -- so they were asserting the wrong behavior and are gone.
# Section 7 below pins what replaced it: the link follows the artist the
# page is already showing.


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
# `--text-muted` -- defined in neither, so most of its colors fell back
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


# ── 7. Find Venues follows the page's own artist ──────────────────────
#
# 2026-11-19, the owner: *"Find Venues is a little confusing. It should
# never expand to show users' artists like it currently does, this is
# confusing. Admin page AND user-profile page, don't show Find Venues
# button. After User chooses an artist to view, now we can show 'Find
# Venues', because we know which artist they are searching with."*
#
# That last sentence removes the problem instead of decorating it. The
# submenu existed only to ask "which of your acts?" -- but the page the
# person is already on usually answers that, because the artist calendar
# and editor both carry `?artist_id=`. Where it is known, link straight
# to it; where it is not, show nothing.

def test_the_submenu_is_gone():
    src = DD_JS.read_text()
    assert "gf-dd-sub-find-venues" not in src, "it must never expand"
    assert "userArtists.map(" not in src.split("const entityLinks")[0], \
        "no per-act list on the Find Venues entry"


def test_the_link_comes_from_the_pages_own_artist_id():
    src = DD_JS.read_text()
    i = src.index("let findVenuesLink = '';")
    block = src[i:i + 900]
    assert "new URLSearchParams(window.location.search).get('artist_id')" in block
    assert "/app/venue-discovery.html?artist_id=" in block


def test_a_page_with_no_artist_shows_nothing():
    """Admin and user-profile carry no artist_id, so they get no link --
    which is the ask, and falls out of the rule rather than needing a
    per-page exclusion list."""
    src = DD_JS.read_text()
    i = src.index("let findVenuesLink = '';")
    block = src[i:i + 900]
    assert "_pageArtistId" in block
    assert "? userArtists.find" in block or "userArtists.find(" in block
    # No page is named explicitly; the rule does the work.
    assert "admin.html" not in block and "user-profile.html" not in block


def test_a_crafted_artist_id_cannot_produce_a_link():
    """The id is checked against the viewer's OWN acts. Otherwise a URL
    someone typed yields a link that asks for preferred status as
    somebody else's band."""
    src = DD_JS.read_text()
    i = src.index("let findVenuesLink = '';")
    block = src[i:i + 900]
    assert "userArtists.find(a => String(a.id) === String(_pageArtistId))" in block


def test_the_menu_survives_a_failure_here():
    """Sign Out matters more than this link."""
    src = DD_JS.read_text()
    i = src.index("let findVenuesLink = '';")
    assert "catch" in src[i:i + 1100]


# ── 8. the venue finder's header matches the other artist pages ───────

def test_its_header_has_the_same_actions():
    """*"add the header options at the top like all the other pages, keep
    this all consistent."*"""
    html = DISCOVERY.read_text()
    for el in ('id="artistCalendarBtn"', 'id="artistProfileBtn"',
               'id="artistEditBtn"', 'artist-showcases.html'):
        assert el in html, el


def test_the_odd_one_off_buttons_are_gone():
    """No other page carries either; both already live in the dropdown."""
    html = DISCOVERY.read_text()
    assert 'href="/app/user-profile.html">User Profile</a>' not in html
    assert 'onclick="logout()"' not in html


def test_the_header_links_are_stamped_with_the_artist():
    """Each button must get an href ASSIGNED, not merely be mentioned.
    An earlier version of this test only checked the ids appeared in the
    file, which a comment satisfies -- a mutant that deleted the
    assignment went unnoticed."""
    import re as _re

    src = (ROOT / "app" / "static" / "js" / "venue-discovery-init.js").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.lstrip().startswith("//"))
    for btn in ("cal", "edit"):
        assert _re.search(rf"{btn}\.href\s*=", code), f"{btn} href is never set"
    assert "artistCalendarBtn" in code and "artistEditBtn" in code
    assert "artist-book-gigs.html?artist_id=" in code
    assert "artist-edit.html?artist_id=" in code
    assert "applyVanityToLinks" in code, "same vanity handling as the other pages"


# ── 9. the cards say what they mean ───────────────────────────────────

def test_approved_now_reads_preferred():
    """*"What does button 'Approved' mean? artist is Preferred? if so, say
    that."*"""
    src = DISCOVERY_JS.read_text()
    assert "Preferred</span>" in src
    assert "Approved</span>" not in src
    assert "Not Requested" not in src, "the negative said it too"


def test_view_gigs_scopes_the_calendar_to_that_venue():
    """*"this takes me to the calendar page, but is misleading since I
    would think it would only show me this venues gigs."*"""
    src = DISCOVERY_JS.read_text()
    assert "artist_id=${artistId}&venue_id=${venue.id}" in src
    assert "View Their Gigs" in src


def test_the_description_line_is_gone():
    """*"the Description for each venue is bright white, just remove this
    all together."* It was colored with --text-secondary, which nothing
    defines, so it fell back to full brightness."""
    import re as _re

    src = DISCOVERY_JS.read_text()
    # The comment explaining the removal names both things, so strip
    # comment blocks (HTML and //) before comparing.
    code = _re.sub(r"<!--.*?-->", "", src, flags=_re.S)
    code = "\n".join(l for l in code.split("\n")
                     if not l.lstrip().startswith("//"))
    assert "venue.description" not in code
    assert "--text-secondary" not in code


def test_the_facts_are_labelled_and_stated_either_way():
    """*"don't like the icons, just list them: Pay: $150.00  Stage: No"*.

    The old row only pushed a feature when the venue HAD it, so "no
    stage" and "never filled it in" looked identical.
    """
    src = DISCOVERY_JS.read_text()
    assert "detail-icon" not in src, "the icons are gone"
    assert 'fact("Pay"' in src
    for label in ("Stage", "Sound", "Lighting", "Engineer"):
        assert f'fact("{label}", yn(' in src, f"{label} must be stated either way"
    assert 'yn = (v) => (v === 1 || v === true) ? "Yes" : "No"' in src
    # Capacity too: "not said" is a different answer from a small room,
    # and the old row simply omitted it.
    assert 'fact("Capacity", venue.venue_size || "Not set")' in src


def test_the_facts_are_ordered_money_size_then_the_yes_nos():
    """2026-11-19: *"put Capacity right after Pay"*. The two numbers an
    artist weighs first, then the four yes/nos."""
    src = DISCOVERY_JS.read_text()
    i = src.index("const features = [")
    block = src[i:src.index("];", i)]
    order = [m for m in ("Pay", "Capacity", "Stage", "Sound", "Lighting",
                         "Engineer") if f'fact("{m}"' in block]
    assert order == ["Pay", "Capacity", "Stage", "Sound", "Lighting",
                     "Engineer"], order


def test_the_facts_sit_on_one_aligned_row():
    """Three goes at this one, and the reasoning is the test:

      1. *"put all of these on one line now"* -- an `auto-fit,
         minmax(150px, 1fr)` grid broke six facts into two or three ROWS.
      2. A flex row fixed that, but flex sizes each item to its content,
         so "Pay: $200.00" pushed everything after it sideways and no two
         cards agreed.
      3. *"make these vertically align with each other so everything is
         in line."* -- six FIXED columns: one row, and every card's
         columns land in the same place.
    """
    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    i = css.index(".venue-details {")
    block = css[i:css.index("}", i)]
    assert "display: grid" in block
    assert "repeat(6, minmax(0, 1fr))" in block, \
        "a fixed count is what makes cards agree; auto-fit does not"
    assert "auto-fit" not in block, "auto-fit is what wrapped them into rows"


def test_every_fact_is_rendered_so_the_columns_can_align():
    """The fixed column count only works because no card ever omits a
    fact -- an omitted one shifts that card's remaining columns out of
    line with its neighbours. This is why Capacity renders "Not set"."""
    src = DISCOVERY_JS.read_text()
    i = src.index("const features = [")
    block = src[i:src.index("];", i)]
    # No conditional pushes: the array is a flat list of six.
    assert "features.push" not in src[i:i + 1200], \
        "a conditional fact breaks the alignment"
    assert block.count("fact(") == 6, block.count("fact(")


def test_a_long_value_cannot_push_its_neighbours():
    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    i = css.index(".detail-item {")
    block = css[i:css.index("}", i)]
    assert "white-space: nowrap" in block
    assert "text-overflow: ellipsis" in block


def test_the_label_has_its_own_dim_style():
    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    assert ".detail-label" in css
    i = css.index(".detail-label")
    assert "--text-gray" in css[i:i + 160], "the label is dim, the value is not"


# ── 10. the calendar honours ?venue_id= ───────────────────────────────

def test_the_deep_link_reuses_the_one_existing_helper():
    """`searchVenueFromPreferred` already expands the panel, fills the
    venue and re-filters. A second copy of that sequence is how the two
    would drift -- and while the panel is COLLAPSED, applyFilters ignores
    it entirely and matches on the artist's profile instead, so expanding
    is not optional."""
    src = (ROOT / "app" / "static" / "js" / "artist-book-gigs-init.js").read_text()
    i = src.index("_applyVenueDeepLink")
    block = src[i:i + 1400]
    assert "get('venue_id')" in block
    assert "searchVenueFromPreferred" in block


def test_the_name_is_fetched_so_a_quiet_venue_still_filters():
    """Taking the name from the loaded gigs would fail for exactly the
    venues the finder exists to surface -- the ones with nothing posted."""
    src = (ROOT / "app" / "static" / "js" / "artist-book-gigs-init.js").read_text()
    i = src.index("_applyVenueDeepLink")
    block = src[i:i + 1400]
    assert "/api/venues/" in block and "/public" in block




# ── 11. the venue buttons under the calendar ──────────────────────────
#
# 2026-11-19, the owner: *"love this new feature: Showing only gigs at
# Enegren Brewing / Show all venues...however, let's expand this somehow.
# Show All Venues goes back to basic state, but it would be good if user
# can click all venues that are in this area and have gigs...maybe this
# current line is expandable, and all venues would be listed as buttons,
# user can click on and off to show on calendar instantly."*

def test_the_buttons_exist_and_are_built_from_gigs_in_range():
    html = BG_HTML.read_text()
    js = BG_JS.read_text()
    assert 'id="venueToggles"' in html
    assert "function _renderVenueToggles(inRange)" in js
    assert "_renderVenueToggles(_beforeVenueFilter)" in js


def test_they_are_built_BEFORE_the_venue_filter_runs():
    """The subtle one. Building from the post-filter set would delete a
    venue's own button the moment you switched it off -- and then there
    would be no way to switch it back on."""
    js = BG_JS.read_text()
    i = js.index("const _beforeVenueFilter = filtered.slice();")
    j = js.index("if (filters.venue) {", i)
    k = js.index("_applyVenueScope(filtered)", i)
    assert i < j and i < k, "the snapshot must come first"
    # And the collapsed exit does the same thing in the same order.
    c = js.index("_renderVenueToggles(gigs);")
    assert c < js.index("gigs = _applyVenueScope(gigs);")


def test_off_is_what_is_recorded_not_on():
    """The buttons all start ON, so "nothing excluded" and "nothing
    chosen" must mean the same thing -- otherwise a fresh page renders an
    empty calendar."""
    js = BG_JS.read_text()
    assert "const _venueOff = new Set();" in js
    i = js.index("function _applyVenueScope(rows)")
    block = js[i:i + 320]
    assert "if (!_venueOff.size) return rows;" in block, \
        "an empty set must mean show everything"
    assert "!_venueOff.has(String(g.venue_id))" in block


def test_a_click_refilters_immediately():
    """*"click on and off to show on calendar instantly"*."""
    js = BG_JS.read_text()
    i = js.index("wrap.querySelectorAll('.venue-toggle')")
    block = js[i:i + 420]
    assert "_venueOff.delete(id)" in block and "_venueOff.add(id)" in block
    assert "applyFilters();" in block




# The four tests that lived here pinned a "Hiding 1 venue / Show all
# venues" banner under the Search Gigs panel. The owner removed it:
# *"just remove this line here, we now have this info on the calendar
# section, no need here."* Right -- the venue buttons show which venues
# are on at a glance and the Show All Venues highlight says whether any
# are off, so the sentence was the third place saying it, in a panel the
# person may not even have open. What replaced them:


def test_nothing_restates_the_scope_under_search_gigs():
    html = BG_HTML.read_text()
    js = BG_JS.read_text()
    assert "venueScopeNotice" not in html
    assert "venueScopeNotice" not in js
    # The owner's words are quoted in a comment where the banner used to
    # be, so compare against the code with comments stripped.
    code = "\n".join(l for l in js.split("\n")
                     if not l.lstrip().startswith(("//", "*", "/**", "/*")))
    assert "Hiding" not in code, "the banner's wording should be gone with it"
    assert "Show all venues" not in code, "its clear-link too"


def test_the_highlight_is_what_reports_the_scope_now():
    js = BG_JS.read_text()
    assert "function _renderVenueScopeButton()" in js
    # Called on BOTH exits of applyFilters, like the filter itself.
    assert js.count("_renderVenueScopeButton();") == 2, \
        js.count("_renderVenueScopeButton();")




def test_show_all_venues_is_a_true_toggle_that_drives_the_list():
    """2026-11-19, the owner, in two messages:

      *"if user clicks the button 'Show All Venues' instead of Arrow, turn
       the button off, all venues should be unchecked, nothing is
       selected, AND engage the arrow so all venues are shown but none are
       highlighted."*

      *"vice versa, if user then selects the Show All Venues again, when
       it's off, un-engage the arrow button, hiding all venues again, but
       all are clicked on or showing."*

    So: ON -> OFF unchecks everything and OPENS the list; OFF -> ON checks
    everything and CLOSES it.
    """
    js = BG_JS.read_text()
    i = js.index("allBtn.addEventListener('click'")
    block = js[i:i + 1800]

    # The on/off question is asked once, from the real state.
    assert "const _isOn = _venueOff.size === 0" in block

    on_branch = block[block.index("if (_isOn) {"):block.index("} else {")]
    off_branch = block[block.index("} else {"):]

    # ON -> OFF: everything unchecked, list opened.
    assert "_venueIdsInView.forEach(id => _venueOff.add(id))" in on_branch
    assert "applyFilters()" in on_branch
    # Asserted as the call AFTER the unchecking, not merely present in the
    # branch: the first-click guard above it also opens the list, so a
    # mutant that deleted this one went unnoticed.
    after = on_branch[on_branch.index("_venueOff.add(id)"):]
    assert "_setVenueListOpen(true)" in after, \
        "unchecking everything must open the list to choose from"

    # OFF -> ON: everything checked, list closed.
    assert "_venueOff.clear()" in off_branch
    assert "_setVenueListOpen(false)" in off_branch
    assert "applyFilters()" in off_branch


def test_turning_it_on_also_clears_the_venue_box():
    """"All venues" has to mean all venues, and the venue box in Search
    Gigs is the other thing that narrows them -- it is what a
    `?venue_id=` deep link fills in, and this button is the only way back
    from that since the banner with the clear link was removed."""
    js = BG_JS.read_text()
    i = js.index("allBtn.addEventListener('click'")
    block = js[i:i + 1800]
    off_branch = block[block.index("} else {"):]
    assert "_vBox.value = ''" in off_branch
    # And the box counts toward "is it on", or clicking would do nothing
    # when only the box was narrowing.
    assert "!(_vBox && _vBox.value.trim())" in block


def test_all_means_every_venue_currently_in_range():
    """`_venueIdsInView` is refreshed by the renderer, which is the only
    thing that knows what "all" currently means -- and it is recorded
    BEFORE the remaining early return, or an empty view would leave the
    button acting on a stale list.

    It used to be read against the ONE-venue return, and that ordering
    was what made the single-venue state dangerous rather than merely
    quiet: the id was recorded, so Show All Venues could switch a venue
    off that had no button to switch back on. The guard now only fires
    at zero, where there is nothing to record either way, so this pins
    the ordering against the return that is actually left.
    """
    js = BG_JS.read_text()
    fn = _bg_fn("_renderVenueToggles")
    assert "let _venueIdsInView = [];" in js
    assert js.count("_venueIdsInView = venues.map(v => v.id);") == 1
    i = fn.index("_venueIdsInView = venues.map(v => v.id);")
    j = fn.index("if (!venues.length) {")
    assert i < j, "it must be set before the early return"


def test_the_first_click_cannot_silently_do_nothing():
    """If the list has never rendered there is nothing to switch off, so
    the click opens it instead of appearing broken."""
    js = BG_JS.read_text()
    i = js.index("allBtn.addEventListener('click'")
    block = js[i:i + 1800]
    assert "if (!_venueIdsInView.length)" in block


def test_the_arrow_stays_independent_of_the_button():
    """It opens the list without changing what is selected -- the whole
    point of having both controls."""
    js = BG_JS.read_text()
    i = js.index("arrow.addEventListener('click'")
    block = js[i:i + 400]
    assert "_setVenueListOpen" in block
    assert "_venueOff" not in block, "the arrow must not change selections"
    assert "applyFilters" not in block


def _bg_fn(name):
    """One function out of `artist.book-gigs.js`, sliced to its braces.

    Replaces the 2400-character windows these tests used to read.
    `_renderVenueToggles` grew past one of them while being fixed, and a
    window that is too SMALL fails loudly while one that is too large
    passes on the next function's code -- the half that does not
    announce itself (CLAUDE.md: *"fixed windows and def-to-def slices
    widen or truncate silently"*).
    """
    src = BG_JS.read_text()
    m = re.search(r"function\s+%s\s*\(" % re.escape(name), src)
    assert m, "not found: %s" % name
    at = m.start()
    i, depth = src.index("{", at), 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[at:j + 1]
    raise AssertionError("unbalanced braces in %s" % name)


def test_one_venue_is_still_a_choice():
    """Reversed on 2026-11-23, and the reversal is the interesting part.

    This test used to assert the opposite -- `venues.length < 2` returned
    early, on the reasoning that *"a single button that can only hide
    everything is a trap"*. Then the owner: *"fridays past calendar, show
    all venues, the arrow doesnt show Venue Dmoe but its gigs show on
    calendar."*

    Measured before touching anything: `GET /api/gigs?artist_id=1`
    returns 32 gigs and all 32 are Venue Demo's -- Wolfe Canyon is
    hidden and the Aztec hand-books, so both are correctly gone for that
    artist. One venue in view, so the list was emptied and the arrow
    opened onto nothing above a calendar full of gigs.

    And the trap was the other way round. `_venueIdsInView` is recorded
    ABOVE the return, so Show All Venues switched that single venue off,
    emptied the calendar and left the list closed, because
    `_setVenueListOpen` will not open a wrap with no children. A blank
    calendar, no visible cause, and the only route back is the control
    that caused it.

    ZERO stays an early return: the wrap carries its own bottom padding.
    """
    fn = _bg_fn("_renderVenueToggles")
    assert "venues.length < 2" not in fn, (
        "one venue in view must still get a button -- see this test's "
        "docstring for what suppressing it did")
    assert "if (!venues.length) {" in fn, (
        "zero venues must still return early, or an empty flex row "
        "leaves a strip of dead space under an empty calendar")
    # The behavior itself is driven in tests/js/one_venue_is_still_a_choice.js;
    # this pins the source so the early return cannot come back silently.


def test_the_one_venue_list_is_driven_in_a_browser():
    """Source text is not behavior. A green assertion over a string
    proves the characters are present, not that the function renders a
    button -- which is how a helper that had never once run looked like
    coverage here before (CLAUDE.md / memory)."""
    import subprocess
    res = subprocess.run(["node", "tests/js/one_venue_is_still_a_choice.js"],
                         cwd=str(ROOT), capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "ALL PASS" in res.stdout


def test_a_venue_that_left_the_area_does_not_stay_hidden():
    """Otherwise narrowing the city, then widening it again, silently
    keeps gigs hidden at a venue whose button is no longer on screen."""
    block = _bg_fn("_renderVenueToggles")
    assert "_venueOff.delete(id)" in block
    assert "!byId.has(id)" in block


def test_the_rows_really_carry_a_venue_id():
    """The toggles key on `g.venue_id`. If the calendar's gig rows did not
    carry it, every button would key on undefined and the filter would do
    nothing -- the silent no-op this codebase keeps producing."""
    js = BG_JS.read_text()
    assert "g.venue_id" in js
    # And something else on this page already relies on it, which is the
    # evidence that it is really there.
    assert "myGigs.filter(g => g.venue_id === gig.venue_id)" in js


def test_the_buttons_look_like_the_other_pills():
    html = BG_HTML.read_text()
    assert ".venue-toggle" in html
    i = html.index(".venue-toggle {")
    block = html[i:html.index("}", i)]
    assert "border-radius: 6px" in block
    assert '.venue-toggle[data-active="true"]' in html, "an on state"


def test_the_act_name_shows_beside_the_logo():
    """2026-11-19, the owner: *"i don't see next to logo at the very top
    'Fridays Past' like the other headers show."*

    They were right, and I looked in the wrong place twice: it is in no
    page's markup, `<title>` or heading. `artist-book-gigs-init.js`
    REPLACES `.logo`'s innerHTML after fetching the artist, appending a
    cyan `[Name]` span. The finder now does the same thing, in the same
    shape, because the two headers have to look like one header.
    """
    src = (ROOT / "app" / "static" / "js" / "venue-discovery-init.js").read_text()
    assert "querySelector('.logo')" in src
    assert "logo.innerHTML" in src
    assert "/api/artists/" in src
    i = src.index("logo.innerHTML")
    block = src[i:i + 700]
    assert "var(--cyan)" in block, "the same cyan as the calendar page"
    # Bracketed, as on the other pages: the name is appended between a
    # literal "[" at the end of the span's opening tag and a "]" before
    # the close.
    assert ';">[' in block and "+ safe + ']</span>'" in block, \
        "the name is bracketed, as on the other pages"


def test_it_matches_the_calendar_pages_shape():
    """Pinned against the original rather than described, so the two
    cannot drift into looking like different headers."""
    cal = (ROOT / "app" / "static" / "js" / "artist-book-gigs-init.js").read_text()
    disc = (ROOT / "app" / "static" / "js" / "venue-discovery-init.js").read_text()
    for marker in ("height:44px;width:auto;flex-shrink:0;",
                   "font: 600 0.875rem",
                   "-webkit-text-fill-color: var(--cyan)",
                   "margin-left: 24px"):
        assert marker in cal, f"the calendar page changed: {marker}"
        assert marker in disc, f"the finder does not match on: {marker}"


def test_the_name_is_escaped_before_it_reaches_innerHTML():
    """It goes in via innerHTML, so an act called `<script>` must not."""
    src = (ROOT / "app" / "static" / "js" / "venue-discovery-init.js").read_text()
    i = src.index("logo.innerHTML")
    pre = src[max(0, i - 500):i]
    assert "replace(/[<>&\"']/g" in pre, "the name is not escaped"


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_the_header_suite_runs_against_a_real_dom():
    """Source greps could not catch a mutant that put `if (true) return;`
    above the logo injection -- the strings were all still there. This
    suite EXECUTES the init script and reads the resulting DOM."""
    r = subprocess.run(
        [shutil.which("node"),
         str(ROOT / "tests" / "js" / "venue_discovery_header.js")],
        cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# ── 12. nobody is handed the catalog ────────────────────────────────
#
# 2026-11-19, the owner: *"i don't want anyone to see all venues no
# matter what. they can search by city and that's it. if city is blank,
# just return blank results."* Then: *"Yes, implement 'no one sees all
# venues' like you suggested."*
#
# The UI alone could not deliver it: the page fetched every venue and
# filtered locally, so the full list was one devtools tab away. These
# tests are about the ENDPOINT, because that is where the promise either
# holds or does not.

def test_a_blank_search_returns_nothing_not_everything(db):
    """The whole ask, in one assertion."""
    _seed_venues(db)
    assert _names(db, _U(7703), city=None, state=None) == set()


def test_an_unplaceable_city_returns_nothing(db):
    """A typo must not fall back to the catalog -- which is exactly the
    shape of bug that would make all of this pointless."""
    _seed_venues(db)
    assert _names(db, _U(7703), city="Zzzznotacity") == set()


def test_a_city_returns_only_what_is_near_it(db):
    _seed_venues(db)
    assert "Real Room" in _names(db, _U(7703), city="Austin", state="TX")
    # A different city, far away, with the same radius.
    assert _names(db, _U(7703), city="Shawnee", state="KS") == set()


def test_coordinates_never_reach_the_client(db):
    """They are selected only to measure the radius here. A search result
    has no business carrying a venue's exact position."""
    _seed_venues(db)
    rows = list_public_venues.__wrapped__(
        request=None, city="Austin", state="TX", radius=20, q=None,
        user=_U(7703), db=db)
    assert rows, "expected at least one row to inspect"
    for r in rows:
        assert "latitude" not in r and "longitude" not in r


def test_a_venue_with_no_coordinates_is_not_offered(db):
    """It cannot be placed, so it cannot be said to be nearby. Offering it
    anyway would be a hole straight back to "everything"."""
    _seed_venues(db)
    db.execute(_sa_text(
        "INSERT INTO venues (id, user_id, venue_name, city, state, is_test) "
        "VALUES (7803, 7701, 'Nowhere Room', 'Austin', 'TX', 0)"))
    db.commit()
    assert "Nowhere Room" not in _names(db, _U(7703), city="Austin", state="TX")


def test_the_radius_is_clamped_on_the_server(db):
    """`max="100"` in the markup is a hint a browser enforces and a curl
    does not. The point of this endpoint is that no caller can widen its
    way to the catalog."""
    _seed_venues(db)
    assert "min(100, max(0, int(radius or 20)))" in _public_venues_fn()
    # And it really does not widen: Shawnee is ~700 miles from Austin.
    assert _names(db, _U(7703), city="Shawnee", state="KS", radius=5000) == set()


def test_a_name_search_is_capped(db):
    """`q=a` must not be a way to walk the catalog a letter at a time."""
    _seed_venues(db)
    fn = _public_venues_fn()
    assert "out[:25]" in fn, (
        "the 25-row cap on a name search is gone, so `q=a` walks the "
        "catalog a letter at a time")


def test_the_name_search_still_honours_the_test_gate(db):
    """It is the same endpoint, so the is_test rule cannot be bypassed by
    asking by name instead of by city."""
    _seed_venues(db)
    got = _names(db, _U(7703), city=None, state=None, q="Room")
    assert "Real Room" in got
    assert "Demo Room" not in got


def test_the_external_gig_autocomplete_no_longer_pulls_the_list():
    """The second door. It fetched every venue once and matched names in
    the browser -- the same exposure, and the reason closing only the
    Find Venues page would not have been true."""
    src = (ROOT / "app" / "static" / "js" / "artist-external-gigs.js").read_text()
    assert "_loadVenues" not in src, "the whole-list fetch is gone"
    assert "fetch('/api/venues/public?q=" in src, "it asks the server to match"
    i = src.index("async function _searchVenues(q)")
    assert "encodeURIComponent(q)" in src[i:i + 500]


# ── 13. the city is defaulted, required, and the radius is bounded ────

def test_the_city_defaults_to_the_acts_own():
    """*"make sure we default to the artist city for City, autofilled in
    and sorted."* A blank box returns nothing now, so an empty first
    screen would read as a broken page."""
    src = DISCOVERY_JS.read_text()
    assert "async function seedCityFromArtist()" in src
    i = src.index("async function seedCityFromArtist()")
    block = src[i:i + 800]
    assert "a.city" in block
    assert "cityEl.value.trim()" in block, "it must never overwrite typing"
    assert "await seedCityFromArtist();" in src, "and it has to be called"


def test_the_page_says_why_it_is_empty():
    """Two different empty states. "No venues found" on a page nobody has
    given a city reads as "there are none"."""
    src = DISCOVERY_JS.read_text()
    assert "Enter a city to find venues" in src
    assert "No venues within that radius" in src


def test_a_blank_city_skips_the_request_entirely():
    src = DISCOVERY_JS.read_text()
    i = src.index("if (!city.trim())")
    block = src[i:i + 320]
    assert "allVenues = []" in block
    assert "return;" in block


def test_the_state_dropdown_is_gone_but_the_pair_still_travels():
    """*"remove 'States' dropdown, as they type a city, we autopopulate
    with city/state, so if multiple states for same city, they can choose
    which one."* The hidden field is what `initCityAutocomplete` writes
    the chosen state into, so it has to stay in the DOM."""
    html = DISCOVERY.read_text()
    assert '<option value="">All States</option>' not in html
    # Attribute order follows the Search Gigs markup now that the rows
    # were taken from it, so match on both parts rather than one string.
    i = html.index('id="stateSelect"')
    assert 'type="hidden"' in html[max(0, i - 60):i + 60]
    src = DISCOVERY_JS.read_text()
    assert "&state=" in src, "the state still reaches the server"


def test_the_radius_is_a_bounded_number_input_in_both_places():
    """*"mile radius on find venue, make it text entered like Search Gigs
    is, default to 20. limiting to 100 is fine, but we should tell user
    0-100 is acceptable everywhere we use this field."*"""
    for page, el in ((DISCOVERY, "radiusSelect"), (BG_HTML, "mileRadius")):
        html = page.read_text()
        i = html.index(f'id="{el}"')
        block = html[max(0, i - 200):i + 260]
        assert 'type="number"' in block, f"{el} is not a number input"
        assert 'value="20"' in block, f"{el} does not default to 20"
        # 1, not 0 (2026-12-03). The owner, after an earlier draft read
        # 0 as "no limit": *"make sure 0 doesn't make the limit unlimited
        # so every venue across country shows up. let's change this range
        # 1-100, so 0 can't be entered at all."* Anything below 1 clamps
        # UP to 1 on the server too -- `within_radius_sql` documents why
        # nothing may come to mean unfiltered by the back door.
        assert 'min="1"' in block and 'max="100"' in block, f"{el} is unbounded"
        # ...and the range is stated IN THE LABEL now, not in a chip
        # beside the box: *"ove the 1-100 after Mile RAdius like 'Mile
        # Radius (1-100) TEXT BOX', do the same under 'Search Gigs'
        # section and anywhere else we use the Mile Radius option."*
        assert "Mile Radius (1&ndash;100)" in html, \
            f"{el}'s range is not stated to the user, in its label"
    assert "<select id=\"radiusSelect\"" not in DISCOVERY.read_text()


def test_the_show_all_venues_label_never_changes():
    """2026-11-19, the owner: *"when unchecking a venue, just un highlight
    the 'Show All Venues' button, don't change it's text."*

    The count it used to announce is already on the line below, and a
    button whose words change under the pointer reads as a different
    button.
    """
    js = BG_JS.read_text()
    i = js.index("const allBtn = document.getElementById('venueScopeAllBtn');")
    block = js[i:i + 1400]
    assert "allBtn.textContent" not in block, "the label must stay put"
    # Only the highlight moves, and it still moves.
    for prop in ("style.background", "style.borderColor", "style.color"):
        assert f"allBtn.{prop}" in block, prop
    assert "data-active" in block, "and the state is still recorded"


def test_the_label_lives_in_the_markup_only():
    """One definition of the words, so nothing can rewrite them.

    Scoped to the BUTTON: the banner below it carries its own "Show all
    venues" clear-link, which is a different element and legitimately
    says so. An earlier version of this test banned the phrase from the
    whole file and tripped on that link.
    """
    import re as _re

    html = BG_HTML.read_text()
    i = html.index('id="venueScopeAllBtn"')
    assert "Show All Venues" in html[i:i + 600]

    js = BG_JS.read_text()
    code = "\n".join(l for l in js.split("\n")
                     if not l.lstrip().startswith(("//", "*", "/**", "/*")))
    # Nothing may write the button's label or contents.
    assert not _re.search(r"allBtn\.(textContent|innerHTML|innerText)\s*=", code), \
        "the button's words belong to the markup, not the script"


# ── 14. the finder's search bar reads like Search Gigs ────────────────
#
# 2026-11-19, the owner: *"venue discovery page, radius, let's add the
# text 'Mile Radius' before the text box, so user knows what it is. Do
# this for Venue and City too, exactly the same as the Search Gigs
# section. make this venue discovery page the same width as all the other
# pages too, now it's narrower, keep it the same as Calendar page."*

def test_each_input_has_a_label_in_front_of_it():
    """Three bare placeholders before this, and a number box with "20" in
    it says nothing about what 20 means."""
    html = DISCOVERY.read_text()
    # The Mile Radius label carries its range (2026-12-03), so the match
    # is on the label's OPENING text rather than the whole element.
    for label, el in (("Search by Venue</label>", "searchInput"),
                      ("City</label>", "cityInput"),
                      ("Mile Radius (1&ndash;100)</label>", "radiusSelect")):
        i = html.index(f'id="{el}"')
        before = html[max(0, i - 400):i]
        assert f">{label}" in before, f"{el} has no label before it"


def test_the_labels_match_the_search_gigs_panel_exactly():
    """*"exactly the same as the Search Gigs section."* Pinned against the
    original, so the two searches cannot drift into looking different."""
    gigs = BG_HTML.read_text()
    disc = DISCOVERY.read_text()
    wide = ("font-size: 0.8rem; color: var(--text-muted); "
            "white-space: nowrap; min-width: 110px;")
    # There is no NARROW any more (2026-12-03). Mile Radius was the only
    # label at 75px, and it went to 110 when its range moved into it --
    # so every label in both panels is now one width, which is what
    # "exactly the same" was reaching for in the first place.
    assert wide in gigs, "the Search Gigs panel changed"
    assert "min-width: 75px" not in gigs and "min-width: 75px" not in disc, \
        "the odd-width label is back; all of them share one width now"

    # Checked PER LABEL, not just "the string appears somewhere in the
    # file": an earlier version passed a mutant that narrowed one label,
    # because another label's copy of the style still matched.
    def _style_of(html, text):
        i = html.index(f">{text}</label>")
        start = html.rindex('<label style="', 0, i) + len('<label style="')
        return html[start:html.index('"', start)]

    assert _style_of(disc, "Search by Venue") == wide
    assert _style_of(disc, "City") == wide
    assert _style_of(disc, "Mile Radius (1&ndash;100)") == wide
    # And the same wording as Search Gigs, not a variant.
    assert _style_of(gigs, "Mile Radius (1&ndash;100)") == wide
    assert _style_of(gigs, "Search by Venue") == wide


def test_the_rows_ARE_the_search_gigs_rows():
    """2026-11-19, the owner: *"just literally use the exact same two
    lines as currently in 'Search Gigs' on calendar page. we already have
    those, so use them again!"*

    So this compares the finder's two rows against the calendar's rather
    than describing them -- the grid ratios, the label widths and the
    amenity buttons all have to be the same markup, not a likeness of it.
    """
    disc = DISCOVERY.read_text()
    gigs = BG_HTML.read_text()

    # Row 1 and Row 2 grid ratios, straight from the Search Gigs panel.
    for ratio in ("grid-template-columns: 2fr 1.5fr 1fr",
                  "grid-template-columns: 1fr 1fr 1fr 1fr"):
        assert ratio in gigs, f"the Search Gigs panel changed: {ratio}"
        assert ratio in disc, f"the finder does not match on: {ratio}"

    # The hand-rolled bar and its one-of-N chips are gone with it.
    css = disc[disc.index("<style>"):disc.index("</style>")]
    assert ".search-bar {" not in css
    assert ".filter-chip {" not in css
    assert 'class="filter-chip"' not in disc


def test_the_amenities_are_independent_toggles_now():
    """*"The buttons 'Has Stage', sound equipment, lighting, make these
    multi selectable, not just one as currently."* The chips were
    one-of-N: picking Lighting silently dropped Has Stage. Row 2's
    `.amenity-toggle` buttons have always been independent, which is why
    reusing it answered this by itself."""
    disc = DISCOVERY.read_text()
    js = DISCOVERY_JS.read_text()
    for el in ("hasStage", "hasSoundEquipment", "hasLighting"):
        assert f'id="{el}" class="amenity-toggle"' in disc, el
        assert f'_on("{el}")' in js, f"{el} is not read independently"
    # Each is its own `if`, not an if/else chain.
    i = js.index('if (_on("hasStage"))')
    block = js[i:i + 420]
    assert "else if" not in block, "an else-if chain is one-of-N again"
    # And they share the calendar's two states.
    assert '"✓ Yes"' in js and '"Any"' in js


def test_minimum_pay_came_along_and_is_filtered():
    """*"it has minium pay too, which is useful for artists..."*"""
    disc = DISCOVERY.read_text()
    js = DISCOVERY_JS.read_text()
    assert 'id="minPay"' in disc
    assert "Minimum Pay ($)" in disc
    assert "_minPay" in js
    i = js.index("const _minPay")
    block = js[i:i + 700]
    assert "default_pay_dollars" in block
    assert "default_pay_cents" in block


def test_a_venue_with_no_stated_pay_is_not_hidden_by_a_minimum():
    """"Unknown" is not "too low". Dropping them would hide most of the
    list on any value above zero, which is the opposite of useful."""
    js = DISCOVERY_JS.read_text()
    i = js.index("const _minPay")
    block = js[i:i + 700]
    assert "return true;        // never stated" in block
    assert "pay === 0 ? true" in block


def test_the_page_is_as_wide_as_the_calendar():
    """Two caps were making it narrow: this page's own column, and
    `.container`, which gigsfill.css pins at 1100px. The calendar does not
    use `.container` at all -- it sets `var(--container-max)`."""
    html = DISCOVERY.read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    assert "main.container { max-width: var(--container-max); }" in css
    assert "max-width: none" in css, "the inner column must not re-cap it"
    assert "max-width: 1000px" not in css and "max-width: 760px" not in css
    # The same token the calendar page uses.
    assert "var(--container-max)" in BG_HTML.read_text()


def test_the_standalone_range_hint_is_gone():
    """It moved onto the radius row, and then INTO the label.

    2026-12-03, the owner: *"ove the 1-100 after Mile RAdius like 'Mile
    Radius (1-100) TEXT BOX', do the same under 'Search Gigs' section
    and anywhere else we use the Mile Radius option."* So the chip that
    sat after the box is gone as well, and the range is read as part of
    the field's name -- which is where somebody looks before typing
    rather than after.
    """
    html = DISCOVERY.read_text()
    assert "Mile radius: 0&ndash;100." not in html, "the old standalone hint"
    i = html.index('id="radiusSelect"')
    before = html[max(0, i - 400):i]
    assert "Mile Radius (1&ndash;100)</label>" in before, \
        "the range is not in the label, where it is read before typing"
    # And no leftover chip after the box saying it a second time.
    assert "&ndash;100</span>" not in html[i:i + 400], \
        "the standalone range chip is back beside the field"
