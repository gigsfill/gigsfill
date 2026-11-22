"""A panel injected into the gig modal must be removed when it reopens.

2026-11-22, the owner, creating a gig: *"venue user creating new gig, the
modal is showing the top section, that say show artists you havent heard
from yet...something wrong"*.

`openGigModal` reuses ONE modal element for every state — create, edit,
booked, past, cancelled, in-progress. Three panels inject themselves
*outside* that element's own markup, as siblings before `.modal-section`:
the waitlist banner, the blast banner, and (since 2026-11-21) the
availability roster with its Pick / Unpick / Ask / Offer Slot controls.

Nothing in the modal's open path clears a sibling it did not create, so
each one has to be named in the teardown list near the top of
`openGigModal`. The waitlist and blast banners were, and that list's own
comment already spelled out this exact failure —

    *"a banner from a previously-opened gig ... sticks in the DOM and
    appears on the next modal open — even on a brand-new empty-day Create
    Gig modal where no gig context exists yet"*

— but the roster panel, added later, never joined it. So opening a real gig
and then clicking an empty day showed the previous gig's roster and chase
list on top of the Create Gig form, asking the venue about a gig that does
not exist yet.

The teardown is the rule; this file is what makes the rule hold for the
NEXT panel. A per-panel assertion would not: the defect is an omission, and
only something that enumerates the panels can see one missing.
"""
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "app", "static", "js", "venue.create-gigs.js")


def _code():
    """The file with comments stripped.

    Required, not tidiness: this test looks for panel ids and for the
    teardown list, and the comment block above that list NAMES the ids it
    tears down. Reading the prose would let the check pass on the comment
    explaining the bug — the self-match that has caught checks in this repo
    nine times, including the one documenting the first nine.
    """
    src = open(SRC, encoding="utf-8").read()
    src = re.sub(r"/\*[\s\S]*?\*/", " ", src)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1 ", src)


def _js_fn(src, name):
    """One JS function, sliced to its own braces.

    Brace-matched rather than windowed: `openGigModal` is around 1,200
    lines, so a fixed window would truncate it and a slice "to the next
    function keyword" would stop at the first helper declared inside it.
    CLAUDE.md's standing rule, and the reason it exists.
    """
    m = re.search(r"(async\s+)?function\s+%s\s*\(" % re.escape(name), src)
    assert m, "not found: %s" % name
    at = m.start()
    i, depth = src.index("{", at), 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[at:j + 1]
    raise AssertionError("unbalanced braces in %s" % name)


_REMOVE_LIST = re.compile(
    r"\[([^\]]*?)\]\s*\.forEach\(\s*id\s*=>\s*\{[^}]*?"
    r"getElementById\(id\)[^}]*?\.remove\(\)",
    re.S)


def _teardown_ids(code):
    """Every id the gig modal's own open path removes on entry.

    Scoped to `openGigModal`'s body, and the scoping is the point: this
    file holds six `forEach(id => ...remove())` lists in different
    functions, and the first draft of this check matched one of them —
    `['_msgArtistBtn','_rateArtistBtn']`, in an unrelated path — so it read
    an id set with no panels in it and reported every panel missing. A
    panel torn down somewhere else in the file is not torn down when the
    modal reopens, which is the only moment that matters here.

    All such lists inside that body are unioned, because the teardown being
    split across two statements is a refactor, not a defect.
    """
    body = _js_fn(code, "openGigModal")
    ids = set()
    for m in _REMOVE_LIST.finditer(body):
        ids |= set(re.findall(r"['\"]([\w-]+)['\"]", m.group(1)))
    return ids


def _injected_panel_ids(code):
    """Every `el.id = 'venue-...'` assigned in the file.

    Scoped to the `venue-` prefix, which is the convention the three
    modal-sibling panels share and nothing else in this file uses: the
    other ids assigned here are overlays and buttons that live inside their
    own containers and are torn down with them. A rule over ALL assigned
    ids would demand the teardown of elements that must not be torn down,
    and the cheapest way out of a wrong rule is to weaken it.
    """
    return set(re.findall(r"\.id\s*=\s*['\"](venue-[\w-]*)['\"]", code))


def test_the_teardown_list_is_actually_found():
    """Before asserting anything about the list, prove it was located.

    Without this, a refactor that reshapes the `.forEach` makes
    `_teardown_ids` return an empty set and every check below passes
    against nothing — a green suite meaning untested, which this repo has
    shipped once already.
    """
    ids = _teardown_ids(_code())
    assert ids, (
        "the gig modal's panel teardown list could not be found inside "
        "openGigModal -- if it was reshaped, update `_teardown_ids`, "
        "because until then this file asserts nothing")
    assert len(ids) >= 3, ids


def test_every_injected_panel_is_in_the_teardown_list():
    """The reported bug, as a rule."""
    code = _code()
    panels = _injected_panel_ids(code)
    assert panels, (
        "no `venue-*` panel ids found -- the naming convention this check "
        "relies on has changed, so it needs rewriting, not deleting")
    missing = sorted(panels - _teardown_ids(code))
    assert not missing, (
        "these panels inject themselves as siblings of the gig modal and "
        "are never removed when it reopens, so they appear over the next "
        "gig -- including a Create Gig form with no gig at all: %s" % missing)


def test_the_roster_panel_specifically():
    """Named, because this is the one that shipped broken and because it is
    the worst of the three to leak: the banners are text, while the roster
    carries Pick, Unpick, Ask and Offer Slot — live controls bound to the
    PREVIOUS gig's id, sitting on a form for a gig that does not exist."""
    assert "venue-gig-roster" in _teardown_ids(_code())


@pytest.mark.parametrize("panel", ["venue-waitlist-banner",
                                   "venue-blast-banner",
                                   "venue-gig-roster"])
def test_each_known_panel_stays_covered(panel):
    """A lock per panel, so removing one fails with its own name rather
    than inside a set difference."""
    assert panel in _teardown_ids(_code())
