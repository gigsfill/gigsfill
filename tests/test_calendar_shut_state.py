"""The artist profile's Hide Calendar button has to actually hide it.

Reported 2026-10-24: clicking "Hide calendar" left the calendar on screen.

`#v2CalMain` carries the class `.v2-cal-body`, and the stylesheet collapses
the section with `#sec-calendar.shut .v2-cal-body { display: none }`. But
`v2BackToCal()` sets `style.display = "block"` INLINE on that same element,
and an inline style outranks a stylesheet rule. `v2ToggleCal` calls
`v2BackToCal()` whenever it opens, so after the first open the inline style
permanently defeated the shut class. It worked before the first open only
because there was no inline style there yet to win.

The close path now clears the property instead of fighting it with
!important, handing control back to the class.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js" / "artist-profile-v2.js"
HTML = ROOT / "app" / "artist-profile.html"


def test_closing_clears_the_inline_display_it_set_while_open():
    src = JS.read_text(encoding="utf-8")
    assert 'removeProperty("display")' in src, (
        "v2ToggleCal must clear the inline display on #v2CalMain when closing; "
        "otherwise .shut cannot collapse an element that has been opened once"
    )


def test_the_shut_rule_still_targets_the_class_the_markup_uses():
    """If #v2CalMain ever stops being a .v2-cal-body, the CSS stops matching
    and the button silently does nothing again."""
    html = HTML.read_text(encoding="utf-8")
    assert re.search(r'class="v2-cal-body"\s+id="v2CalMain"', html), \
        "#v2CalMain must keep the .v2-cal-body class the .shut rule targets"
    assert "#sec-calendar.shut .v2-cal-body" in html, \
        "the .shut rule that collapses the calendar body is missing"


def test_the_fix_is_not_an_important_override():
    """!important here would beat the inline style but also every future
    legitimate inline change; the property is cleared instead."""
    html = HTML.read_text(encoding="utf-8")
    m = re.search(r'#sec-calendar\.shut \.v2-cal-body[^}]*\}', html)
    assert m and "!important" not in m.group(0), \
        "the shut rule should not need !important"
