"""Every inline on*= handler must name something that exists.

2026-12-01, found on the full sweep: `app/admin.html` carried a **"Show
More"** button whose handler was `loadMoreVenues()`, a function defined in
no script on that page or anywhere else in the repo. It could not throw,
because nothing ever un-hid its row -- but un-hiding the row was all it
would have taken, and the control had nothing to do either way, since
`searchVenueOverrides` renders every row it gets into a scrolling
container. Removed rather than wired.

Nothing static caught it before: `node --check` only parses the JS, and
the name appeared exactly once in the whole tree, so a grep for it looked
like a definition.

**What counts as "exists":** a function declaration, a `window.X =`, an
`X = function`/arrow, or a method name on an object literal, found in an
inline `<script>` on the page or in a `/app/static/js/*.js` the page
actually loads. A page cannot borrow a handler from a script it does not
load, which is the other half of this bug class.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "app"
JS = APP / "static" / "js"

#: Built-ins and host methods. These appear in handlers as METHOD calls
#: (`e.preventDefault()`), and the matcher below already skips anything
#: preceded by a dot -- this is the belt for names that also appear bare.
BUILTINS = {
    "if", "for", "while", "return", "function", "typeof", "new", "delete",
    "void", "switch", "catch", "try", "throw", "do", "else", "in", "of",
    "parseInt", "parseFloat", "String", "Number", "Boolean", "Array",
    "Object", "JSON", "Math", "Date", "RegExp", "Set", "Map", "Promise",
    "alert", "confirm", "prompt", "setTimeout", "setInterval",
    "clearTimeout", "clearInterval", "encodeURIComponent",
    "decodeURIComponent", "encodeURI", "decodeURI", "fetch", "isNaN",
    "URLSearchParams", "FormData", "Error", "console",
}


def _pages():
    return sorted(APP.glob("*.html"))


def _available(page_src):
    """Every callable name this page can reach."""
    pool = page_src
    for name in re.findall(r'src="/app/static/js/([^"?]+)', page_src):
        f = JS / name
        if f.exists():
            pool += "\n" + f.read_text()
    names = set()
    names |= set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)", pool))
    names |= set(re.findall(r"window\.([A-Za-z_$][\w$]*)\s*=", pool))
    names |= set(re.findall(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\()", pool))
    names |= set(re.findall(r"^\s*([A-Za-z_$][\w$]*)\s*[:(]", pool, re.M))
    names |= set(re.findall(r"\b([A-Za-z_$][\w$]*)\s*:\s*(?:async\s*)?function", pool))
    return names


def _handler_calls(page_src):
    """Bare function names called from an inline handler.

    `(?<![.\\w$])` is what keeps `e.preventDefault()` and
    `document.getElementById()` out: those are METHOD calls, and a method
    belongs to its object, not to the page's namespace. Without it this
    test reports a dozen built-ins on every page and gets ignored.
    """
    out = set()
    for m in re.finditer(
            r'on(?:click|change|input|submit|focus|blur|keyup|keydown)="([^"]*)"',
            page_src):
        for c in re.finditer(r"(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(", m.group(1)):
            out.add(c.group(1))
    return out - BUILTINS


@pytest.mark.parametrize("page", _pages(), ids=lambda p: p.name)
def test_every_inline_handler_resolves(page):
    src = page.read_text()
    avail = _available(src)
    dead = sorted(n for n in _handler_calls(src) if n not in avail)
    assert not dead, (
        f"{page.name} has inline handlers naming functions that exist in no "
        f"script it loads: {dead}")


def test_the_matcher_would_catch_the_one_that_shipped():
    """Guards the guard. If `_handler_calls` or `_available` ever stops
    seeing this shape, every assertion above goes quietly vacuous -- which
    is how a sweep passes a tree full of dead buttons.
    """
    page = ('<html><body>'
            '<button onclick="loadMoreVenues()">Show More</button>'
            '<script>function somethingElse() {}</script>'
            '</body></html>')
    assert "loadMoreVenues" in _handler_calls(page)
    assert "loadMoreVenues" not in _available(page)
    assert "somethingElse" in _available(page)


def test_the_matcher_does_not_flag_a_method_call():
    """The reason the first draft of this sweep was unusable: it reported
    `getElementById`, `preventDefault` and `scrollIntoView` on ten pages."""
    page = ('<html><body><button onclick="event.preventDefault(); '
            'document.getElementById(\'x\').scrollIntoView()">x</button>'
            '</body></html>')
    assert _handler_calls(page) == set(), _handler_calls(page)
