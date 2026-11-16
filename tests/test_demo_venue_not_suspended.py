"""A demo venue never opens on "Venue Suspended".

Found 2026-11-11 while seeding a venue to film: the brand-new demo
account loaded its calendar and was covered by a non-dismissible modal
reading "Your venue is suspended because: No payment card on file ...
You cannot create new gigs".

`/api/stripe/venue/{id}/payment-status` had already been taught this on
2026-10-14 -- it leaves `payment_status` as "active" for an `is_test`
venue, because "these exist to be shown to a real business, and a mockup
that opens on Venue Suspended is worse than no mockup" -- and it returns
a flag so the pages can skip the gate. The create-gig gate read it.
`venue-payment-guard.js` did not, and its condition is

    data.payment_status === 'suspended' || !data.has_card

so the second half fired on the very status the first half had just
found to be fine. A demo venue can never have a card; that is the point
of a demo venue.

The modal is deliberately non-dismissible, so this was not a cosmetic
problem: the page could not be used at all.

**2026-11-15: these tests were string assertions and this is the rewrite.**
They searched the shipped source for `if (data.is_test) {` and
`if venue["is_test"]:`. Both lines were then generalised -- a FREE TRIAL
is also a real venue that owes nothing, so the server now answers one
question, `card_required`, that covers demos and trials together -- and
five tests failed over a rule they all still obeyed. A test that reads
source cannot tell a passing branch from a failing one, which is the
same lesson the lineup-row bug taught twice. The behaviour is now driven
through the shipped guard under node and through the real endpoint, and
`tests/js/free_trial_card_gates.js` holds the browser half.
"""
import os
import re
import shutil
import subprocess
import types
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "app/venue-create-gigs.html"


# ── the page, driven rather than read ─────────────────────────────────────

def test_the_guard_and_the_gate_let_a_demo_venue_through():
    """Runs the shipped venue-payment-guard.js and venue-stripe-payment.js
    against stubbed endpoints. Covers what the old string assertions were
    reaching for: a demo gets no modal, a modal already up is cleared, the
    status is still published for the rest of the page, and a real billed
    venue with no card is still stopped.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT, "tests", "js", "free_trial_card_gates.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=60, cwd=str(ROOT))
    assert res.returncode == 0, res.stdout + res.stderr
    out = res.stdout
    # Named cases, so a harness that silently stops running one is caught.
    for needed in ("demo venue, no card -> no modal",
                   "demo venue: clears a modal already up",
                   "demo venue: still publishes the status",
                   "billed venue, finished setup, no card -> modal",
                   "billed venue, no card -> blocked"):
        assert needed in out, needed


def test_the_page_loads_a_fresh_copy():
    """Cached JS is how a fix like this fails to arrive."""
    m = re.search(r"venue-payment-guard\.js\?v=(\d+)", PAGE.read_text())
    assert m, "the guard is no longer versioned on the page"
    assert int(m.group(1)) >= 4, "bump the ?v= so browsers fetch the fix"


# ── the endpoint it depends on ────────────────────────────────────────────

@pytest.fixture
def venue_db(db):
    db.execute(text("CREATE TABLE IF NOT EXISTS gig_slots (id INTEGER PRIMARY KEY "
                    "AUTOINCREMENT, gig_id INTEGER, status TEXT, artist_id INTEGER)"))
    db.execute(text("INSERT INTO users (id, first_name, last_name, email, "
                    "   password_hash, is_admin) "
                    "VALUES (1, 'A', 'B', 'v@x.c', 'x', 'false')"))
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, is_test, "
                    "   payment_status) VALUES "
                    "   (1, 1, 'Demo Room', 1, 'active'), "
                    "   (2, 1, 'The Deck',  0, 'active')"))
    for vid in (1, 2):
        db.execute(text("INSERT INTO entity_payment_settings (entity_type, "
                        "   entity_id, stripe_customer_id, stripe_payment_method_id) "
                        "VALUES ('venue', :v, '', '')"), {"v": vid})
    db.commit()
    return db


def _status(db, venue_id):
    from backend.routes.stripe_connect import get_venue_payment_status
    return get_venue_payment_status(
        venue_id, user=types.SimpleNamespace(id=1, is_admin="false"), db=db)


def test_the_endpoint_reports_a_demo_as_active(venue_db):
    """The half of this that was already right, pinned so the two halves
    cannot drift apart again — now by calling it rather than reading it."""
    out = _status(venue_db, 1)
    assert out["is_test"] is True
    assert out["card_required"] is False
    assert out["payment_status"] == "active"
    assert venue_db.execute(text(
        "SELECT payment_status FROM venues WHERE id = 1")).scalar() == "active"


def test_a_real_venue_with_no_card_is_still_stopped(venue_db):
    """The gate exists for a reason: a venue with no card cannot pay the
    artists it books, nor the platform fee it owes."""
    out = _status(venue_db, 2)
    assert out["is_test"] is False
    assert out["card_required"] is True
    assert out["payment_status"] == "suspended"
    assert venue_db.execute(text(
        "SELECT payment_suspension_reason FROM venues WHERE id = 2"
    )).scalar() == "No payment card on file"


def test_a_demo_venue_already_suspended_is_let_back_out(venue_db):
    """A venue marked is_test after it had been auto-suspended was reported
    active while the database still said suspended — and that column is what
    hides it from public gig search and the open-gig digest."""
    venue_db.execute(text(
        "UPDATE venues SET payment_status = 'suspended', "
        "    payment_suspension_reason = 'No payment card on file' WHERE id = 1"))
    venue_db.commit()
    assert _status(venue_db, 1)["payment_status"] == "active"
    assert venue_db.execute(text(
        "SELECT payment_status FROM venues WHERE id = 1")).scalar() == "active"
