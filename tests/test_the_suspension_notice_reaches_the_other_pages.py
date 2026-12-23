"""A suspended venue could sit on venue-edit with no idea why.

2026-11-18, the owner: *"yes do both, i have meeting tomorrow, want this
thing humming!"* — the second of the two.

`venue-payment-guard.js` was loaded on exactly one page. I had reported
four pages as needing it and that was wrong: of the four, only
`venue-edit.html` is a logged-in venue-admin page.

  * `venue-prospects.html` is an **admin** tab, linked from admin.html.
  * `venue-discovery.html` is the artist-facing "Find Venues" page.
  * `venue-email-center.html` is the stale copy the live UI never loads —
    both references to it in the tree are comments saying so.

None of the three carries a `venue_id`, and the guard returns immediately
without one, so adding it to them would have been inert code on two pages
that are not even venue-facing.

**And on venue-edit the default blocking modal would be wrong.** Editing
the venue profile is deliberately NOT gated by
`services/venue_suspension.py` — a suspended venue has to be able to fix
its own details and talk to the artists it owes. A non-dismissible wall
there would block something the server permits, which is worse than
saying nothing at all. Hence the `notice` mode: same facts, same action
button, dismissible.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUARD = (ROOT / "app" / "static" / "js" / "venue-payment-guard.js").read_text()


def _page(name):
    return (ROOT / "app" / f"{name}.html").read_text()


def _code(js):
    """JS with BOTH comment forms stripped.

    Every negative assertion below has to run against this. A comment
    explaining *why* something was rejected contains the very string the
    assertion forbids, so `assert "#payments" not in src` fails on the
    sentence "`#payments` would be an inert fragment". Caught three times
    in one day; this is the fix rather than a narrower slice each time.

    Both forms, because the first version of this helper stripped only
    `//` and the file's `/** ... */` header mentions `#payments` too — the
    helper itself needed the same lesson applied twice.
    """
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    out = []
    for line in js.splitlines():
        i = line.find("//")
        # Leave a URL's "//" alone.
        if i >= 0 and "://" not in line[max(0, i - 1):i + 3]:
            line = line[:i]
        out.append(line)
    return "\n".join(out)


# ══ which pages get it ═══════════════════════════════════════════════════

def test_the_blocking_wall_is_on_the_page_where_things_are_actually_blocked():
    html = _page("venue-create-gigs")
    assert "venue-payment-guard.js" in html
    assert "VENUE_GUARD_MODE" not in html, (
        "the gig console must use the default 'block' mode")


def test_venue_edit_gets_a_notice_not_a_wall():
    """Profile editing stays permitted while suspended, so the notice must
    be closeable."""
    html = _page("venue-edit")
    assert "venue-payment-guard.js" in html
    assert "window.VENUE_GUARD_MODE = 'notice'" in html
    # The mode must be set BEFORE the guard loads, or the guard reads the
    # default and walls the page off.
    assert html.index("VENUE_GUARD_MODE") < html.index("venue-payment-guard.js")


def test_venue_edit_can_render_the_modal_it_asks_for():
    """The guard calls `window.showStyledModal`. A page that opts in
    without the house modal system would fail silently at the one moment
    it matters."""
    html = _page("venue-edit")
    assert "gf-modals.js" in html
    assert html.index("gf-modals.js") < html.index("venue-payment-guard.js")


@pytest.mark.parametrize("page,why", [
    ("venue-prospects", "an admin tab, linked only from admin.html"),
    ("venue-discovery", "the artist-facing Find Venues page"),
    ("venue-email-center", "the stale copy the live UI never loads"),
])
def test_this_page_deliberately_has_no_guard(page, why):
    html = _page(page)
    assert "venue-payment-guard.js" not in html, f"{page} is {why}"
    # The reason it would be inert anyway: no venue_id to read.
    assert "venue_id" not in html, (
        f"{page} gained a venue_id — re-check whether it now needs the guard")


# ══ what the notice says ═════════════════════════════════════════════════

def test_the_mode_decides_dismissibility_and_nothing_else_does():
    assert "window.VENUE_GUARD_MODE === 'notice'" in GUARD
    assert "{ dismissible: MODE === 'notice' }" in GUARD
    assert "{ dismissible: false }" not in _code(GUARD), (
        "a hardcoded false would wall off the notice pages too")


def test_no_negative_assertion_in_this_file_can_be_fooled_by_a_comment():
    """Guards the guard: `_code` must actually remove the sentence that
    broke the first version of the test below."""
    # Both comment forms mention it, and both must be stripped.
    assert "`#payments` would be an" in GUARD, (
        "the // comment is gone; this test is now vacuous")
    assert "(`#payments` is an inert fragment" in GUARD, (
        "the /** */ header comment is gone; this test is now vacuous")
    assert "#payments" not in _code(GUARD)


def test_the_list_matches_what_the_server_actually_refuses():
    """It used to claim only "cannot create new gigs", written when the
    server checked the flag nowhere at all."""
    for refused in ("post or edit gigs", "book artists", "approve bookings",
                    "send blasts"):
        assert refused in GUARD, refused
    assert "cannot create</strong> new gigs" not in _code(GUARD), (
        "the stale list is back")


def test_the_notice_says_booked_gigs_are_not_cancelled():
    """Freeze-never-cancel is invisible unless it is stated, and a venue
    that thinks it cannot cancel is a venue whose artists find out at the
    door."""
    assert "booked gigs are not cancelled" in GUARD
    assert "Cancelling, messaging" in GUARD
    assert "stay available" in GUARD
    # 2026-12-23: and the licensing records, which the server never gated --
    # the wall was the only thing in the way, so the sentence listing what
    # survives a suspension had to gain them when the way in was added.
    assert "PRO licensing records" in GUARD
    # And that the money resolves itself once they pay.
    assert "retried automatically" in GUARD


def test_the_action_button_works_on_a_page_with_no_payments_tab():
    """venue-edit has no tab strip, so clicking a tab button is not an
    option — it has to navigate."""
    code = _code(GUARD)
    i = code.index("Go to Payments")
    block = code[i:i + 1400]
    assert "if (paymentsBtn) {" in block, "still switch the tab where there is one"
    assert "window.location.href" in block, "navigate where there is not"
    assert "tab=payments" in block
    assert "#payments" not in block, (
        "a hash fragment is inert; neither calendar page reads location.hash")
    assert "encodeURIComponent(venueId)" in block


def test_the_navigation_target_is_a_link_the_destination_understands():
    """Pinned to the venue page's own deep-link support, so neither half
    can drift alone."""
    init = (ROOT / "app" / "static" / "js" / "venue-create-gigs-init.js").read_text()
    assert "params.get('tab')" in init
    assert "switchTab(_tabParam)" in init


def test_the_guard_still_skips_a_demo_venue_and_a_free_trial():
    """The 2026-11-11 and 11-15 fixes. A mockup that opens on "Venue
    Suspended" is worse than no mockup, and a free trial owes nothing."""
    assert "data.is_test || data.card_required === false" in GUARD


def test_every_page_that_loads_the_guard_is_on_the_same_version():
    """A stale cache-buster on one page means two different guards live at
    once, and the notice/block split is exactly the kind of thing that
    goes wrong invisibly."""
    vers = set()
    for p in (ROOT / "app").glob("*.html"):
        for m in re.finditer(r"venue-payment-guard\.js\?v=(\d+)", p.read_text()):
            vers.add(m.group(1))
    assert len(vers) == 1, f"guard served at mixed versions: {sorted(vers)}"
