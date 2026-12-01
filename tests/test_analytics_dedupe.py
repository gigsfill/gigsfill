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

import pytest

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


# ── Coverage ──────────────────────────────────────────────────────────────
#
# Audited 2026-10-26: seven pages carried no tracker at all, including
# signup — the last step of the funnel. gf-track.js only ever DEFINED
# window.gfTrack, so a page could load it and still record nothing; that is
# exactly how those seven drifted. Arrival is now declarative:
#     <script src=".../gf-track.js?v=4" data-page="contract_sign">

import pathlib

APP = ROOT / "app"
TRAIL = ROOT / "backend" / "services" / "traffic_trails.py"

# Pages with nothing worth measuring, or that are a redirect shell.
# Pages that deliberately record nothing, each with the reason. An empty
# exemption list is the goal; a name in here is a decision, not a gap.
_EXEMPT: set = {
    # 2026-12-01: a redirect, not a page. Showcases became a tab on
    # `artist-book-gigs.html` and this file only `location.replace`s to
    # it, so a tracker here would add a meaningless hop to every trail --
    # and the destination records the arrival itself. The signal is NOT
    # lost: `app-activity.js` reports a deep-linked `?tab=` as an
    # `app_tab` event, so an arrival from a pitch email records
    # `app_page_view: artist-book-gigs` + `app_tab: Showcases`. Pinned by
    # `test_the_showcases_arrival_is_still_recorded` below, because
    # exempting a page and losing its analytics look identical from here.
    "artist-showcases.html",
}


def _pages():
    return [p for p in sorted(APP.glob("*.html")) if p.name not in _EXEMPT]


def test_every_page_carries_a_tracker():
    bare = []
    for p in _pages():
        s = p.read_text(encoding="utf-8", errors="replace")
        if not any(t in s for t in ("gf-track.js", "app-activity.js", "gf-analytics.js")):
            bare.append(p.name)
    assert not bare, f"these pages record nothing at all: {bare}"


def test_gf_track_pages_declare_what_they_are():
    """Loading gf-track.js without data-page records nothing — the trap that
    left seven pages silent. index.html is the exception: it reports its own
    events inline rather than a single arrival."""
    silent = []
    for p in _pages():
        s = p.read_text(encoding="utf-8", errors="replace")
        if "gf-track.js" not in s or p.name == "index.html":
            continue
        if "data-page=" not in s and "gfTrack(" not in s:
            silent.append(p.name)
    assert not silent, f"these load gf-track.js but declare no page: {silent}"


def test_every_declared_page_has_a_human_name_in_trails():
    """An unnamed page shows in a trail as a raw slug."""
    import re
    names = set(re.findall(r'data-page="([a-z_]+)"',
                           "\n".join(p.read_text(errors="replace") for p in _pages())))
    trail = TRAIL.read_text(encoding="utf-8")
    missing = [n for n in sorted(names) if f'"{n}"' not in trail]
    assert not missing, f"PAGE_NAMES in traffic_trails.py is missing: {missing}"


def test_the_showcases_arrival_is_still_recorded():
    """The replacement for `artist-showcases.html`'s own tracker.

    It is in `_EXEMPT` above because it is a redirect now. That is only
    acceptable if the arrival is still recorded somewhere, and "exempt a
    page" and "silently stop measuring a feature" look exactly the same
    from inside the sweep -- so this asserts the three things the signal
    now depends on.

    `APP_PAGE_NAMES["artist-showcases"]` stays regardless: rows written
    before the move carry that page value, and dropping the label would
    make every historic trail read it as a vanity profile URL.
    """
    from backend.services.traffic_trails import APP_PAGE_NAMES

    assert "artist-showcases" in APP_PAGE_NAMES, (
        "historic rows carry this page value; without the label they read "
        "as a vanity profile URL")

    # The destination is tracked at all. Everything else about this is
    # BEHAVIORAL and lives in the jsdom suite below, because the source
    # assertions that used to be here were both too loose to fail: one
    # read `'get("tab")' in act`, which the click handler satisfies on
    # its own, and one read `"switchTab(\'showcases\'" in page`, which is
    # a PREFIX of `switchTab('showcasesX'`. Two mutants survived them.
    page = (APP / "artist-book-gigs.html").read_text(encoding="utf-8")
    assert "app-activity.js" in page


def test_the_showcases_arrival_is_measured_for_real():
    """Runs `app-activity.js` and reads what it actually sends.

    Four cases: a `?tab=showcases` arrival records the page AND the tab
    with no click (how a reader of a pitch email arrives), a click
    records it too, and a plain arrival invents no tab event. The last
    one matters as much as the others -- a tab event on every page load
    would make the number meaningless.
    """
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("node not available")
    script = ROOT / "tests" / "js" / "the_showcases_tab_is_the_only_copy.js"
    res = subprocess.run(["node", str(script)], capture_output=True,
                         text=True, timeout=180, cwd=str(ROOT))
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("arriving at ?tab=showcases records the page",
                   "and records the TAB, with no click",
                   "clicking the tab records it too",
                   "and a plain arrival invents no tab event"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout
