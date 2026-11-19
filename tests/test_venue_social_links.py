"""Venues get YouTube and TikTok, like artists already had.

2026-11-19, the owner: *"venue edit page, need to add YouTube option
under Social Media. we have this under Artist edit page, venue needs it
too. Should also add TikTok, same as Artist page."*

Venues were missing the **columns**, not just the inputs — `venues` had
website / facebook / instagram / twitter / yelp / google_maps and no
youtube, tiktok or spotify. That is almost certainly why the fields were
never added: it looked like a form change and was not.

A field like this has six touch points, and missing any one of them
fails quietly rather than loudly: the input saves into nothing, or the
value is stored and never shown.
"""

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DB = ROOT / "backend" / "db.py"
VENUES = ROOT / "backend" / "routes" / "venues.py"
EDIT_HTML = ROOT / "app" / "venue-edit.html"
EDIT_JS = ROOT / "app" / "static" / "js" / "venue.edit.js"
PROFILE_JS = ROOT / "app" / "static" / "js" / "venue-profile-v2.js"

NEW = ("youtube_url", "tiktok_url")


# ── 1. the column has to exist ─────────────────────────────────────────

@pytest.mark.parametrize("col", NEW)
def test_the_venues_table_has_the_column(col):
    src = DB.read_text()
    i = src.index('_add_columns(cursor, "venues"')
    block = src[i:src.index("])", i)]
    assert f'"{col} TEXT"' in block, f"venues has no {col}"


@pytest.mark.parametrize("col", NEW)
def test_the_orm_mirrors_it(col):
    """`backend/models.py` is kept in sync by hand (CLAUDE.md). Checked on
    the Venue class specifically -- `artists` has had both columns for a
    long time, so a source grep would pass on the artist's copy."""
    from backend.models import Venue

    assert col in Venue.__table__.columns
    src = (ROOT / "backend" / "models.py").read_text()
    i = src.index("class Venue")
    block = src[i:src.index("\nclass ", i + 10)]
    assert col in block, f"Venue class has no {col}"


# ── 2. the endpoint has to accept it and give it back ──────────────────

@pytest.mark.parametrize("col", NEW)
def test_the_update_binds_it(col):
    src = VENUES.read_text()
    assert f"{col} = COALESCE(:{col}, {col})" in src, "the SET clause"
    assert f'"{col}": data.get("{col}")' in src, "the bound parameter"


@pytest.mark.parametrize("col", NEW)
def test_the_public_read_returns_it(col):
    """Stored and never shown is the quiet half of this failure."""
    src = VENUES.read_text()
    i = src.index("social_order,")
    block = src[max(0, i - 900):i]
    assert col in block, f"{col} is not in the public projection"


def test_the_edit_page_read_is_select_star():
    """`GET /api/venues/{id}` uses `SELECT v.*`, so the edit page prefills
    without a projection change. Pinned because if that ever becomes a
    column list, these two fields go blank on the form and nobody will
    connect it to this change."""
    src = VENUES.read_text()
    i = src.index("def get_venue(")
    assert "SELECT v.*" in src[i:i + 400]


# ── 3. the form, in the artist page's order ────────────────────────────

@pytest.mark.parametrize("brand,col,label", [
    ("youtube", "youtube_url", "YouTube"),
    ("tiktok", "tiktok_url", "TikTok"),
])
def test_the_edit_page_has_the_row(brand, col, label):
    html = EDIT_HTML.read_text()
    assert f'data-brand="{brand}"' in html
    assert f'id="{col}"' in html
    assert f"<label>{label}</label>" in html


def test_the_new_rows_sit_where_the_artist_page_puts_them():
    """*"same as Artist page"*, read as the two new rows landing in their
    familiar neighbourhood — YouTube after the Facebook/Instagram pair
    and before X, TikTok straight after X.

    NOT a whole-page order match: the venue page has always put Website
    first, because its "display on public profile" toggle is indented
    under it, and the Facebook/Instagram pair is already swapped between
    the two pages. Both predate this change and neither is worth moving.
    """
    def order(path):
        return [m.group(1) for m in
                re.finditer(r'class="social-row(?: tip-row)?" data-brand="([a-z_]+)"',
                            pathlib.Path(path).read_text())]

    for page in (ROOT / "app" / "artist-edit.html", EDIT_HTML):
        got = order(page)
        for brand in ("youtube", "twitter", "tiktok", "facebook", "instagram"):
            assert brand in got, f"{page.name} lost {brand}"
        assert got.index("youtube") > got.index("facebook"), page.name
        assert got.index("youtube") > got.index("instagram"), page.name
        assert got.index("youtube") < got.index("twitter"), page.name
        assert got.index("tiktok") == got.index("twitter") + 1, page.name


# ── 4. the three JS lists, each of which fails silently ────────────────

@pytest.mark.parametrize("col", NEW)
def test_the_input_is_normalised_like_the_others(col):
    """`urlFields` is what adds the https:// a venue will not type."""
    src = EDIT_JS.read_text()
    i = src.index("const urlFields =")
    assert col in src[i:i + 300]


@pytest.mark.parametrize("col", NEW)
def test_the_value_is_loaded_into_the_form(col):
    src = EDIT_JS.read_text()
    assert f'{{ id: "{col}", field: "{col}" }}' in src, \
        "the form would always open blank"


@pytest.mark.parametrize("col", NEW)
def test_the_input_autosaves(col):
    """Without this the venue types a link, leaves, and it is gone.

    Anchored on `normalFields` itself, not on a field name: an earlier
    version anchored on "default_pay_cents", which appears in BOTH this
    list and the form-load list, so the block it sliced was the wrong one
    and a mutant that emptied the autosave list went unnoticed.
    """
    src = EDIT_JS.read_text()
    i = src.index("const normalFields = [")
    block = src[i:src.index("];", i)]
    assert f'"{col}"' in block


# ── 5. the public profile ──────────────────────────────────────────────

@pytest.mark.parametrize("brand,col,label", [
    ("youtube", "youtube_url", "YouTube"),
    ("tiktok", "tiktok_url", "TikTok"),
])
def test_the_public_profile_renders_the_link(brand, col, label):
    src = PROFILE_JS.read_text()
    i = src.index("var SOCIAL = [")
    block = src[i:src.index("];", i)]
    assert f'"{brand}"' in block and f'"{col}"' in block and f'"{label}"' in block


def test_the_icons_and_brand_colours_already_exist():
    """They do, because the artist profile has rendered these two for a
    while — so this is a check that the shared helper really is shared,
    not that icons were added."""
    src = (ROOT / "app" / "static" / "js" / "social-icons.js").read_text()
    for brand in ("youtube", "tiktok"):
        assert f"{brand}:" in src, f"no icon/colour for {brand}"


def test_the_helper_is_loaded_on_the_venue_profile_page():
    html = (ROOT / "app" / "venue-profile.html").read_text()
    assert "social-icons.js" in html
    assert html.index("social-icons.js") < html.index("venue-profile-v2.js")


# ── 6. drag-to-reorder has to know the new brands ──────────────────────

def test_reordering_survives_the_new_rows():
    """The handle collects `data-brand` in DOM order and PUTs
    `social_order`. A brand missing from the markup would simply never be
    orderable; one missing from the public SOCIAL list would be dropped
    from the render instead of sorted."""
    html = EDIT_HTML.read_text()
    js = PROFILE_JS.read_text()
    i = js.index("var SOCIAL = [")
    rendered = set(re.findall(r'\["([a-z_]+)",', js[i:js.index("];", i)]))
    form = set(re.findall(r'class="social-row" data-brand="([a-z_]+)"', html))
    missing = form - rendered
    assert not missing, f"the form offers brands the profile never renders: {missing}"
