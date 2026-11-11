"""The header is shared chrome: same size on every page.

2026-11-11, reported by the owner: "artist-edit page, the header is
different, fonts are different sizes then when on calendar page for
instance."

Cause: artist-edit.html (and venue-edit.html, the same file's twin) ends
its stylesheet with a "COMPACT OVERRIDES -- match venue-create-gigs
density" block whose `.btn { font-size: 0.75rem !important; padding: 5px
12px !important }` is unscoped. It was written for the page's own form and
caught the header's buttons too, so the same header drawn next to the
calendar's was a size and a half smaller.

The fix is a header exemption that restores gigsfill.css's own .btn
metrics. These tests tie the two together: the exemption has to exist
wherever .btn is compacted, and its numbers have to be the ones
gigsfill.css actually uses -- otherwise the pages drift apart again the
next time the base button changes.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
CSS = APP / "static" / "css" / "gigsfill.css"

# Pages that compact .btn globally in their own <style>.
PAGES = ["artist-edit.html", "venue-edit.html"]


def _block(src, selector):
    """The body of the first rule whose selector text contains `selector`."""
    i = src.index(selector)
    return src[src.index("{", i) + 1:src.index("}", i)]


def base_metrics():
    """gigsfill.css's own .btn: `font: 600 0.8125rem/1 'Inter', sans-serif`
    and `padding: 8px 16px`."""
    body = _block(CSS.read_text(), "\n.btn { ")
    size = re.search(r"font:\s*\d+\s+([\d.]+rem)", body).group(1)
    pad = re.search(r"padding:\s*([^;]+);", body).group(1).strip()
    return size, pad


def test_the_base_button_is_still_shaped_the_way_we_think():
    """If this fails the numbers below are stale, not wrong."""
    size, pad = base_metrics()
    assert size == "0.8125rem"
    assert pad == "8px 16px"


@pytest.mark.parametrize("name", PAGES)
def test_a_page_that_compacts_buttons_exempts_its_header(name):
    src = (APP / name).read_text()
    style = src[:src.index("</style>", src.index("COMPACT OVERRIDES"))]
    assert ".app-header .btn" in style, (
        f"{name} compacts .btn globally with !important and does not put the "
        f"header back; its header buttons are smaller than the calendar's")


@pytest.mark.parametrize("name", PAGES)
def test_the_exemption_uses_the_sites_own_button_metrics(name):
    size, pad = base_metrics()
    body = _block((APP / name).read_text(), ".app-header .btn")
    assert size in body, f"{name}: header button size drifted from gigsfill.css"
    assert pad in body, f"{name}: header button padding drifted from gigsfill.css"
    # The compact rules it is undoing are !important, so this has to be too.
    assert body.count("!important") >= 2, body


@pytest.mark.parametrize("name", PAGES)
def test_the_exemption_also_covers_primary(name):
    """.btn.primary is compacted on its own line, and the header's own
    primary button (Invite User, Save) would otherwise keep the odd size."""
    src = (APP / name).read_text()
    i = src.index(".app-header .btn")
    assert ".app-header .btn.primary" in src[i:src.index("{", i)], (
        f"{name}: the header exemption does not cover .btn.primary")


@pytest.mark.parametrize("name", PAGES)
def test_the_exemption_is_scoped_to_the_header(name):
    """Not a blanket un-compacting: the page's form really is meant to be
    denser than the calendar's."""
    src = (APP / name).read_text()
    i = src.index(".app-header .btn")
    selector = src[i:src.index("{", i)]
    for part in selector.split(","):
        assert part.strip().startswith(".app-header "), selector
