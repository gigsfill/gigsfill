"""A demo venue never opens on "Venue Suspended".

Found 2026-11-11 while seeding a venue to film: the brand-new demo
account loaded its calendar and was covered by a non-dismissible modal
reading "Your venue is suspended because: No payment card on file ...
You cannot create new gigs".

`/api/stripe/venue/{id}/payment-status` had already been taught this on
2026-10-14 -- it leaves `payment_status` as "active" for an `is_test`
venue, because "these exist to be shown to a real business, and a mockup
that opens on Venue Suspended is worse than no mockup" -- and it returns
`is_test` so the pages can skip the gate. The create-gig gate reads it.
`venue-payment-guard.js` did not, and its condition is

    data.payment_status === 'suspended' || !data.has_card

so the second half fired on the very status the first half had just
found to be fine. A demo venue can never have a card; that is the point
of a demo venue.

The modal is deliberately non-dismissible, so this was not a cosmetic
problem: the page could not be used at all.
"""
import re
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "app/static/js/venue-payment-guard.js"
PAGE = ROOT / "app/venue-create-gigs.html"


# ── the page ──────────────────────────────────────────────────────────────

def body():
    src = GUARD.read_text()
    fn = src[src.index("async function checkVenuePaymentStatus"):]
    return fn[:fn.index("\n  function showSuspensionModal")]


def test_the_guard_lets_a_demo_venue_through():
    assert "if (data.is_test) {" in body()


def test_it_checks_before_it_decides_to_suspend():
    """Ordering is the whole fix: the suspension branch must not have run
    already by the time the demo check happens."""
    fn = body()
    assert fn.index("if (data.is_test) {") < fn.index("data.payment_status === 'suspended'")


def test_it_clears_a_modal_that_is_already_up():
    """The status is polled, not read once. A venue flipped to is_test
    while the page is open has to be let out of the modal, and the modal
    is deliberately not dismissible by the person looking at it."""
    fn = body()
    demo = fn[fn.index("if (data.is_test) {"):]
    demo = demo[:demo.index("}")]
    assert "dismissSuspensionModal()" in demo
    assert "suspensionActive = false" in demo


def test_the_status_is_still_published_for_other_scripts():
    """`window._venuePaymentStatus` is what the rest of the page reads to
    decide whether to offer the create-gig button. Returning early
    without setting it would trade a modal for a dead button."""
    fn = body()
    demo = fn[fn.index("if (data.is_test) {"):]
    demo = demo[:demo.index("}")]
    assert "window._venuePaymentStatus = data" in demo


def test_a_real_venue_with_no_card_is_still_stopped():
    """The gate exists for a reason: a venue with no card cannot pay the
    artists it books."""
    assert "data.payment_status === 'suspended' || !data.has_card" in body()


def test_the_page_loads_a_fresh_copy():
    """Cached JS is how a fix like this fails to arrive."""
    m = re.search(r"venue-payment-guard\.js\?v=(\d+)", PAGE.read_text())
    assert m, "the guard is no longer versioned on the page"
    assert int(m.group(1)) >= 3, "bump the ?v= so browsers fetch the fix"


# ── the endpoint it depends on ────────────────────────────────────────────

@pytest.fixture
def venue_db(db):
    for stmt in ("ALTER TABLE venues ADD COLUMN is_test INTEGER DEFAULT 0",
                 "ALTER TABLE venues ADD COLUMN payment_status TEXT",
                 "ALTER TABLE venues ADD COLUMN payment_suspended_at TIMESTAMP",
                 "ALTER TABLE venues ADD COLUMN payment_suspension_reason TEXT"):
        try:
            db.execute(text(stmt))
        except Exception:
            db.rollback()
    db.execute(text("INSERT INTO users (id, email, password_hash) "
                    "VALUES (1, 'v@x.c', 'x')"))
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, is_test) "
                    "VALUES (1, 1, 'Demo Room', 1), (2, 1, 'The Deck', 0)"))
    db.commit()
    return db


def test_the_endpoint_reports_a_demo_as_active(venue_db):
    """The half of this that was already right, pinned so the two halves
    cannot drift apart again."""
    row = venue_db.execute(text(
        "SELECT COALESCE(is_test, 0) AS is_test, payment_status "
        "FROM venues WHERE id = 1")).mappings().first()
    assert row["is_test"] == 1
    src = (ROOT / "backend/routes/stripe_connect.py").read_text()
    fn = src[src.index('def get_venue_payment_status'):]
    fn = fn[:fn.index("\ndef _notify_artists_payment_issue")]
    assert 'if venue["is_test"]:' in fn
    assert '"is_test": bool(venue["is_test"])' in fn
