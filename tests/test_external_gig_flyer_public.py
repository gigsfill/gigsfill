"""A flyer that was uploaded is a flyer that gets shown.

There used to be a "Visible to the public on your artist page" checkbox on
the external-gig modal, writing `flyer_public` on artist_external_gigs and
gating GET /api/public/artists/{id}/external-gigs/{ext}/flyer.

It earned nothing. Uploading a flyer IS the decision to show it, so the
checkbox's only reachable effect was a state where the artist had a flyer
and could not work out why nobody could see it — and the unchecked state
was not visible anywhere afterwards to explain it. Removed 2026-11-10.

The COLUMN stays: dropping one in SQLite means rebuilding the table, for
no gain. These tests pin that nothing reads it, which is the part that
would silently come back.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTES = ROOT / "backend" / "routes" / "artist_external_gigs.py"
EXTJS = ROOT / "app" / "static" / "js" / "artist-external-gigs.js"
BOOK = ROOT / "app" / "artist-book-gigs.html"


def test_no_route_reads_the_flyer_public_column():
    """The gate is what mattered, and SQL is where it lived."""
    src = ROUTES.read_text()
    # Comments may mention it; SQL and dict access may not.
    code = "\n".join(line for line in src.splitlines()
                     if not line.lstrip().startswith("#"))
    for banned in ("COALESCE(flyer_public", "flyer_public,",
                   'd["flyer_public"]', 'out["flyer_public"]',
                   'row.get("flyer_public")'):
        assert banned not in code, banned


def test_the_public_flyer_endpoint_is_ungated():
    """It serves on the same terms as the authenticated one: the file
    exists, or 404."""
    src = ROUTES.read_text()
    fn = src[src.index("def serve_flyer_public("):]
    # Body only: the function's own NAME contains the string.
    body = "\n".join(line for line in fn.splitlines()[1:]
                     if line.strip() and not line.lstrip().startswith("#"))
    assert "_serve_flyer_response" in body
    # No branch of any kind. The gate was an `if`, and so would its
    # replacement be.
    assert "if " not in body, body


def test_the_checkbox_is_gone_from_the_modal():
    assert "extGigFlyerPublic" not in BOOK.read_text()
    assert "extGigFlyerPublic" not in EXTJS.read_text()


def test_the_save_payload_no_longer_sends_it():
    """A front-end that still sent the key would be writing a column
    nothing reads, which is the kind of thing that looks like it works."""
    src = EXTJS.read_text()
    assert "flyer_public" not in src


def test_a_stale_client_cannot_hide_a_flyer():
    """Defence in depth for anyone on a cached bundle: the update payload
    builder must not accept the key at all."""
    from backend.routes.artist_external_gigs import _validate_payload
    out = _validate_payload({"flyer_public": False, "venue_name": "The Mint",
                             "venue_city": "Ventura", "date": "2027-02-22"})
    assert "flyer_public" not in out
    assert out["venue_name"] == "The Mint"


def test_the_column_itself_is_left_alone():
    """Deliberately NOT dropped. If someone later rebuilds the table to
    remove it, that is a schema migration and should be a decision, not a
    side effect of tidying."""
    src = (ROOT / "backend" / "db.py").read_text()
    assert '"flyer_public INTEGER DEFAULT 1"' in src
