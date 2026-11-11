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


def test_the_logo_goes_somewhere():
    """It was a bare <img> in a <div>: nothing to click. gf-logo-link.js
    is not loaded here, and it skips any logo already wrapped in an <a>
    anyway, so the link is explicit."""
    src = PAGE.read_text()
    logo = src[src.index('<div class="logo">'):]
    logo = logo[:logo.index("</div>")]
    assert "<a href=" in logo
    assert "/app/index.html" in logo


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
