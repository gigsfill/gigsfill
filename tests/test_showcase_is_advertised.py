"""The showcase exists in the places people are told what GigsFill does.

2026-11-11, the owner: "add this showcase feature to the homepage under
For Artist popup and anywhere else it should be."

Two places, and the reasoning for each:

  * the homepage "For Artists" panel, which is the feature list a visitor
    reads before signing up;
  * the welcome email, because artists are arriving ahead of venues (a
    real one can verify, look at an empty calendar and never come back),
    and a showcase is the one thing on GigsFill that works with no
    venues at all.

Both say the same two things the feature itself has to say every time:
it produces a headcount, and nobody is charged. Those are the sentences
that stop a showcase reading as ticketing, and a test holds them here as
well as on the pages that run it.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "app" / "index.html"
TEMPLATES = ROOT / "backend" / "email_templates.py"


def artist_panel():
    src = HOME.read_text()
    panel = src[src.index('id="featureModalArtist"'):]
    return panel[:panel.index('id="featureModalVenue"')]


def test_the_artist_panel_lists_it():
    assert "Showcase gigs." in artist_panel()


def test_it_is_near_the_top_of_the_list():
    """The first question a new artist has is whether there is anything
    here for them, and on a night when the answer would otherwise be
    "not yet" this is the one thing that works with no venues."""
    panel = artist_panel()
    items = re.findall(r"<li[^>]*>\s*<strong>([^<]+)</strong>", panel)
    assert "Showcase gigs." in items
    assert items.index("Showcase gigs.") <= 2, items


def test_the_panel_says_nobody_is_charged():
    """The one sentence that stops it reading as ticket sales."""
    panel = artist_panel()
    assert "headcount, not a ticket" in panel
    assert "Nobody is charged" in panel


def test_the_welcome_email_offers_it_to_an_artist_with_nothing_to_book():
    """Artists are signing up ahead of venues. Someone who verifies, sees
    an empty calendar and is told nothing else does not come back."""
    src = TEMPLATES.read_text()
    tpl = src[src.index('"welcome": {'):]
    tpl = tpl[:tpl.index("\n    },")]
    body = tpl[tpl.index("{{#is_artist}}"):tpl.index("{{/is_artist}}")]
    # Comments stripped: the note explaining why this is here contains the
    # word too, and an email nobody reads is not an explanation.
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    assert "showcase" in body.lower()
    assert "headcount" in body.lower()
    # ...and in the artist half of the email, not the venue's.
    venue = tpl[tpl.index("{{#is_venue}}"):tpl.index("{{/is_venue}}")]
    assert "showcase" not in venue.lower()


def test_the_welcome_email_says_nobody_is_charged_either():
    src = TEMPLATES.read_text()
    tpl = src[src.index('"welcome": {'):]
    tpl = tpl[:tpl.index("\n    },")]
    assert "not a ticket" in tpl


def test_the_claim_is_one_the_product_keeps():
    """"Ask your own mailing list" is only true while the list is the
    artist's own. If blasting ever reaches anyone else, these two pieces
    of copy become a lie and this test is the reminder."""
    blast = (ROOT / "backend/services/artist_blast.py").read_text()
    assert "mailable_contacts(db, artist_id)" in blast
