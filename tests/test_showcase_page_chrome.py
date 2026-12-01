"""The ways out of the Showcases page, and the public page's own chrome.

Reported by the owner: "Back to my calendar" dumped them on the login
screen with no way back in, the logo did nothing, the tooltips were the
browser's white boxes, and the public page's wordmark read "FILL".
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "app" / "artist-showcases.html"
PUBLIC = ROOT / "app" / "showcase.html"
APP = ROOT / "app"


def test_back_to_my_calendar_carries_an_artist_id():
    """artist-book-gigs.html without ?artist_id bounces the visitor out
    to the login screen. That is the whole bug: a button labelled "back
    to my calendar" that logged you out."""
    src = PAGE.read_text()
    assert "/app/artist-book-gigs.html?artist_id=" in src
    # And the literal href is a page that works for a user with no
    # artist, not the one that bounces.
    tag = src[src.index('id="backBtn"'):]
    tag = tag[:tag.index(">")]
    assert "/app/artist-book-gigs.html" not in tag, tag


def test_the_logo_goes_to_this_users_calendar():
    """It started as a bare <img> in a <div>: nothing to click. It was
    then wrapped in an <a> to the homepage, which logged people out --
    2026-11-11, the owner asked for the calendar instead, which is where
    the logo goes on all 18 other app pages. gf-logo-link.js resolves
    which calendar from /api/me, and the one thing that makes it leave a
    logo alone is finding it already inside an <a>."""
    src = PAGE.read_text()
    assert '<script src="/app/static/js/gf-logo-link.js' in src
    logo = src[src.index('<div class="logo">'):]
    logo = logo[:logo.index("</div>")]
    assert "<a href=" not in logo, (
        "gf-logo-link.js skips a logo that is already a link, so this one "
        "would keep going wherever the <a> points")
    assert "/app/index.html" not in logo


def test_the_tooltips_are_the_branded_ones():
    """Every other app page loads gf-tooltip.js, which promotes title=
    attributes to the dark/purple tooltip. Without it this page drew the
    browser's own white box next to a dark UI."""
    assert "gf-tooltip.js" in PAGE.read_text()


def test_the_public_page_uses_the_dark_background_wordmark():
    """gigsfill-logo_light.png is the LIGHT-background variant: its GIGS
    is dark, so on this page's #0f1419 it vanished and the wordmark read
    "FILL"."""
    src = PUBLIC.read_text()
    assert "gigsfill-logo_light.png" not in src
    assert "gigsfill-logo.png" in src


def test_the_public_page_offers_a_button_not_an_instruction():
    """"Send them this page" was a sentence with nothing to press, and
    the artist's reach is the entire point of a showcase."""
    src = PUBLIC.read_text()
    assert 'id="share"' in src
    assert "navigator.share" in src        # the native sheet on a phone
    assert "clipboard.writeText" in src    # ...and a fallback everywhere else
    # Not in the rendered copy. The comment explaining why it went is
    # fine; a string the page prints is not.
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.strip().startswith("//"))
    assert "Send them this page" not in code


def test_the_answer_screen_has_no_emoji():
    """A party popper over "Noted" is the site being pleased with itself
    at somebody who just said they cannot come."""
    src = PUBLIC.read_text()
    done = src[src.index("function done(data)"):]
    done = done[:done.index("async function load()")]
    for emoji in ("\\u{1F389}", "\\u{1F44B}", "🎉", "👋"):
        assert emoji not in done, emoji


# ── the page looks like the rest of the app ───────────────────────────────

def test_the_header_carries_the_same_buttons_as_the_other_artist_pages():
    """It had one button where every other artist page has four, which is
    what made it read as a page from somewhere else."""
    src = PAGE.read_text()
    head = src[src.index('<header class="app-header">'):src.index("</header>")]
    for label in ("Book Gigs", "Artist Profile", "Edit Artist Profile",
                  "User Profile"):
        assert label in head, label
    assert 'class="app-header"' in head
    assert 'class="header-inner"' in head
    assert 'class="header-actions"' in head


def test_every_header_link_that_needs_an_artist_id_gets_one():
    """This page is reached without ?artist_id= in the URL, so the hrefs
    are resolved from /api/me -- and a link left pointing at a bare
    artist page bounces the visitor to the login screen."""
    src = PAGE.read_text()
    fn = src[src.index("async function wireHeader()"):]
    fn = fn[:fn.index("\n  })();")]
    for el in ("backBtn", "artistEditBtn", "artistProfileBtn"):
        assert el in fn, el
    assert "artist_id=" in fn


def test_the_contact_list_is_named_and_counted_plainly():
    """2026-11-11, the owner: "'1 total, 1 mailable', what is this 1
    mailable? they should all be mailable, remove this." The heading
    carries the number and nothing else; an unsubscribe or a hard bounce
    is the list working as it should, not a statistic for a heading."""
    src = PAGE.read_text()
    assert '<h2>My Email List <span id="contactCount"' in src
    line = src[src.index('$("contactCount").textContent'):]
    line = line[:line.index(";") + 1]
    assert "cPage.total" in line
    assert "mailable" not in line, line
    assert "total," not in line, line


def test_the_page_uses_the_sites_container_and_panels():
    src = PAGE.read_text()
    assert '<main class="container sh-wrap">' in src
    assert 'class="panel sh-panel"' in src
    assert "'<div class=\"panel sh-card '" in src
    # And states .panel in the same tokens the calendar does, because
    # gigsfill.css has no .panel rule -- each page declares it.
    block = src[src.index(".panel, .sh-panel, .sh-card {"):]
    block = block[:block.index("}")]
    assert "var(--card)" in block
    assert "var(--border)" in block


def test_the_page_loads_the_same_stylesheets_as_the_other_artist_pages():
    """Uniform chrome is mostly uniform CSS."""
    def sheets(p):
        import re
        return set(re.findall(r"static/css/([a-z-]+)\.css", p.read_text()))
    mine = sheets(PAGE)
    theirs = sheets(APP / "artist-edit.html")
    assert theirs <= mine, theirs - mine


def test_the_calendar_links_to_the_showcases_page():
    """Asked for: a Showcase Gigs button, to the left of Show All Booked
    Gigs."""
    book = (APP / "artist-book-gigs.html").read_text()
    assert 'id="artistShowcasesBtn"' in book
    assert (book.index('id="artistShowcasesBtn"')
            < book.index('id="artistShowAllBookedBtn"'))
    assert "/app/artist-showcases.html" in book


# ── Showcases in the tab row (2026-12-01) ────────────────────────────────

def _tab_row(src, prose=True):
    """The `.tabs` div's innerHTML, sliced to its delimiter so a fixed
    window cannot truncate it (CLAUDE.md: never slice to a count).

    `prose=False` strips the HTML comments first, and that is not
    tidiness. The order check below used to fall back to a bare
    `row.index(name)`, and the comment in this very row quotes the
    owner's *"put it to the right of Payments"* -- so deleting the
    Payments BUTTON left the word in place and the test passed on a tab
    row with a tab missing. A scan that can match its own documentation
    is measuring the documentation.
    """
    import re
    i = src.index('<div class="tabs">')
    row = src[i:src.index("</div>", i)]
    return row if prose else re.sub(r"<!--.*?-->", "", row, flags=re.S)


def test_showcases_sits_in_the_tab_row_not_the_header():
    """The owner: *"Showcases in the upper right corner header, let's move
    this to its own tab on the main header and put it to the right of
    Payments."*

    It was a `.btn ghost` beside Edit Artist Profile -- the row for the
    things you visit once -- and an act goes back to this all week.
    """
    src = (APP / "artist-book-gigs.html").read_text()
    row = _tab_row(src)
    assert 'id="artistShowcasesHdrBtn"' in row, (
        "the Showcases entry is not inside the .tabs row")
    head = src[:src.index('<div class="tabs">')]
    assert 'id="artistShowcasesHdrBtn"' not in head, (
        "it is still up in the header too, so there are two of it")


def test_the_tab_order_is_the_one_asked_for():
    """*"...put it to the right of Payments. Then, move Availability tab
    next to it, then, Users, then, Legal/Taxes, then Analytics."*

    Pinned as an ORDER rather than a list of names: the complaint was
    about position, and a reordering pass that happens to keep all nine
    names is exactly what this is for.
    """
    row = _tab_row((APP / "artist-book-gigs.html").read_text(), prose=False)
    wanted = ["Calendar", "Activity Center", "My Venues", "Payments",
              "Showcases", "Availability", "Users", "Legal/Taxes",
              "Analytics"]
    # Every label sits directly after the tag's `>`, and there is no
    # fallback on purpose -- see `_tab_row`. A missing tab is a failure
    # here, not a pass.
    missing = [w for w in wanted if ">" + w not in row]
    assert not missing, "no tab reads " + ", ".join(missing)
    at = [row.index(">" + w) for w in wanted]
    assert at == sorted(at), (
        "the tabs are out of order: "
        + ", ".join(w for _, w in sorted(zip(at, wanted))))


def test_the_showcases_tab_is_a_link_and_not_a_dead_switchtab():
    """It opens its own page, so it must not be wired to `switchTab`.

    `switchTab` resolves the panel FIRST and returns when there is none
    (the blank-page fix of 11-17/11-18), so a `switchTab('showcases')`
    button with no `#showcases-tab` panel is a button that does nothing at
    all -- the exact failure shape this repo keeps finding. Either it is a
    link, or the panel exists; it cannot be neither.
    """
    src = (APP / "artist-book-gigs.html").read_text()
    row = _tab_row(src)
    tag = row[row.index('id="artistShowcasesHdrBtn"'):]
    tag = tag[:tag.index(">")]
    if "switchTab" in row[:row.index('id="artistShowcasesHdrBtn"')][-200:] \
            or "switchTab('showcases'" in src:
        assert 'id="showcases-tab"' in src, (
            "wired to switchTab with no panel to switch to")
    else:
        assert "href=" in tag, tag
        assert "artist-showcases.html" in tag, tag
        # An <a> arrives underlined and baseline-aligned; `.tab` was
        # written for a <button>. Without this rule it reads as a link
        # dropped into a tab bar rather than as a tab.
        assert "a.tab-link {" in src, (
            "the anchor has no rule stripping the underline")
        css = src[src.index("a.tab-link {"):]
        css = css[:css.index("}")]
        assert "text-decoration: none" in css, css
