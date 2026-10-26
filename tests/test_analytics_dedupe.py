"""One visit must not be recorded as two.

Found 2026-10-26 while auditing tracking coverage: 5% of all events were
near-identical pairs ~1s apart, concentrated on profile page views. The
cause is the service worker (sw-register.js) — it serves its cached copy,
the network copy arrives, and the main frame navigates a SECOND time. The
browser reports one navigation entry but two `framenavigated` events, so
every top-level tracking call in the document runs twice.

It is deduped on the server rather than in each tracker, because there are
three of them and a client-side guard cannot survive the second navigation
anyway: that is a fresh document with a fresh `window`.

Two mechanisms, deliberately both:
  * a SELECT-then-INSERT check over the last 5 seconds, which catches a pair
    that straddles a bucket boundary;
  * a UNIQUE index on `dedupe_key` (session|type|payload|5s bucket) with
    INSERT OR IGNORE, which is the only thing that survives two uvicorn
    workers handling both copies in the SAME second — measured: the SELECT
    alone let that pair through.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANALYTICS = ROOT / "backend" / "routes" / "analytics.py"
DB = ROOT / "backend" / "db.py"
TRACK = ROOT / "app" / "static" / "js" / "gf-track.js"
APPACT = ROOT / "app" / "static" / "js" / "app-activity.js"


def test_the_insert_cannot_lose_a_race():
    src = ANALYTICS.read_text(encoding="utf-8")
    assert "INSERT OR IGNORE INTO public_activity" in src, \
        "a plain INSERT races between workers; the unique index must be able to reject"
    assert "dedupe_key" in src, "the insert must carry the dedupe key"


def test_the_unique_index_exists():
    src = DB.read_text(encoding="utf-8")
    assert "idx_public_activity_dedupe" in src
    assert "CREATE UNIQUE INDEX" in src and "dedupe_key" in src


def test_both_mechanisms_are_present():
    """The index alone misses a pair straddling a bucket; the SELECT alone
    loses the same-second race. Removing either reopens a real case."""
    src = ANALYTICS.read_text(encoding="utf-8")
    assert "-5 seconds" in src, "the time-window check was removed"
    assert re.search(r"int\(_t\.time\(\)\)\s*//\s*5", src), "the 5s bucket was removed"


def test_a_page_is_never_its_own_referrer():
    """The second page_view of a visit cited the page itself as the traffic
    source. That is meaningless, and it made the payload differ just enough
    to slip past de-duplication."""
    src = TRACK.read_text(encoding="utf-8")
    assert "location.origin + location.pathname" in src, \
        "gf-track must compare document.referrer against the current page"


def test_in_app_events_carry_a_session():
    """Without one they cannot be grouped into a visit, tied to the public
    page view that preceded them, or de-duplicated at all."""
    src = APPACT.read_text(encoding="utf-8")
    assert "session_id: sessionId()" in src
    assert "gf_session_id" in src, "must reuse the key the other trackers use"
