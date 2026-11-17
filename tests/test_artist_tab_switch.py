"""The artist page's tab switcher, and the blank page it used to produce.

2026-11-17, reported seconds after a brand-new artist finished Stripe
onboarding: *"stripe took me back to the gigsfill page:
...artist-book-gigs.html?artist_id=38&tab=payments....the headers are all
there, but the page is blank. something wrong."*

`checkStripeReturn` calls `switchTab('payments')` with **no button** — it is
reacting to a URL and has no element to hand — and `switchTab` cleared
`active` from every tab and every panel *before* dereferencing `button`.
The TypeError landed in between, so the page kept its header and its tab
strip and rendered no content at all. Every request that pageload made
returned 200, which is why there was nothing in the server log: the failure
was entirely in the browser, on one line.

The second half: nothing on this page read `?tab=`. Stripe's `return_url`
and the "Update Stripe account" link in the account-health email both carry
`tab=payments`, so even without the crash the artist landed on the Calendar
tab and the link looked like it had done nothing.
"""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INIT = pathlib.Path(ROOT, "app/static/js/artist-book-gigs-init.js")


def test_the_switcher_runs_against_the_real_page():
    """Drives tests/js/artist_tab_switch_dom.js, which slices the real
    `switchTab` out of the init file and runs it against the real
    artist-book-gigs.html — including every tab in the strip, with no
    button given."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "artist_tab_switch_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_panel_is_resolved_before_anything_is_cleared():
    """The ordering IS the fix. Clearing first and checking later is what
    turns any bad call into a blank page."""
    src = INIT.read_text()
    fn = src[src.index("function switchTab("):]
    fn = fn[:fn.index("\n}")]
    assert fn.index("getElementById(tabName + '-tab')") < \
        fn.index("querySelectorAll('.tab-content')"), \
        "the target must be found before the page is emptied"
    assert "if (!content) return;" in fn


def test_a_missing_button_is_not_dereferenced():
    src = INIT.read_text()
    fn = src[src.index("function switchTab("):]
    fn = fn[:fn.index("\n}")]
    assert "button.classList.add" not in fn, (
        "switchTab is called from checkStripeReturn with no button at all")
    assert "if (btn) btn.classList.add('active');" in fn


def test_the_stripe_return_still_asks_for_the_payments_tab():
    """If this call ever gains a button argument the test above stops
    covering anything, so pin the caller that has none."""
    src = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    assert "switchTab('payments'); }, 100);" in src


def test_the_tab_query_param_opens_that_tab():
    src = INIT.read_text()
    assert "params.get('tab')" in src
    assert "switchTab(_tabParam)" in src


def test_an_explicit_tab_beats_the_activity_auto_switch():
    """The auto-switch fires after the activity data loads, i.e. after the
    deep link has opened its tab — so a Stripe return would land on Payments
    and then get yanked to Activity."""
    src = INIT.read_text()
    assert "window._activityAutoSwitchDone = Boolean(_tabParam);" in src
    assert "window._activityAutoSwitchDone = false;" not in src


def test_stripe_sends_the_artist_back_to_a_url_the_page_understands():
    """The return_url and the email link both carry `tab=payments`; the page
    has to read it, and the panel id has to exist."""
    src = pathlib.Path(ROOT, "backend/routes/stripe_connect.py").read_text()
    assert "artist-book-gigs.html?artist_id={artist_id}&tab=payments" in src
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    assert 'id="payments-tab"' in page


def test_the_page_serves_the_fixed_file():
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    m = re.search(r"artist-book-gigs-init\.js\?v=(\d+)", page)
    assert m and int(m.group(1)) >= 21, "a cached copy still blanks the page"
