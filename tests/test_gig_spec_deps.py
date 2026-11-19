"""The per-gig spec panel hides what an answer makes meaningless.

2026-11-17, the owner: *"Choosing the option 'This gig differs from my usual
venue setup', all the options that display, the pulldowns show/hide text boxes
and info depending on if activated, like Stage?, it shouldn't show Width,
Depth, Setup Location if No is selected. it currently does. same with Sound
Equipment, Sound Engineer?, Lighting?, Load/In/Out."*
"""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = ROOT / "app/static/js/gig-spec-overrides.js"
VENUE_EDIT = ROOT / "app/static/js/venue.edit.js"


def test_the_panel_runs_against_a_real_dom():
    """tests/js/gig_spec_deps_dom.js drives the real module: each toggle, the
    chained one (engineer details under sound equipment), a venue with no kit
    at all, and a gig loading its own stored copy."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/gig_spec_deps_dom.js"],
                         capture_output=True, text=True, timeout=120,
                         cwd=str(ROOT))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def _depends():
    src = SPEC.read_text()
    block = src[src.index("var DEPENDS = {"):]
    block = block[:block.index("};")]
    return {m.group(1): (m.group(2), m.group(3)) for m in re.finditer(
        r'(\w+):\s*\["(\w+)",\s*"(\w+)"\]', block)}


def test_the_rules_match_the_venue_edit_page():
    """The form was copied from the venue edit page, so the rules are copied
    too. A venue filling in one and then the other must not meet two
    different forms -- and `applyToggles()` over there is the original."""
    deps = _depends()
    src = VENUE_EDIT.read_text()
    toggles = src[src.index("function applyToggles()"):]
    toggles = toggles[:toggles.index("\n}")]

    # Every parent the venue page keys off is a parent here.
    for parent in ("has_stage", "has_sound_equipment", "has_sound_engineer",
                   "has_lighting", "arrival_time_type"):
        assert parent in toggles, parent
        assert any(v[0] == parent for v in deps.values()), parent

    # And the two non-obvious groupings over there hold here as well.
    assert deps["has_sound_engineer"][0] == "has_sound_equipment", (
        "no PA, no engineer to ask about -- 'sound-engineer-group' on the "
        "venue page is hidden by the sound-equipment answer")
    assert deps["load_in_out_details"] == ("arrival_time_type",
                                           "no_earlier_than"), (
        "the venue page hides load in/out on the same condition")
    assert "load_in_out_details" in toggles


def test_the_stage_fields_hang_off_the_stage_question():
    deps = _depends()
    for child in ("stage_width_ft", "stage_depth_ft",
                  "setup_location_description"):
        assert deps[child] == ("has_stage", "true"), child


def test_a_hidden_row_is_emptied_but_still_sent():
    """The gig keeps a COMPLETE copy of the spec, so a hidden field is blank
    rather than missing -- otherwise an overridden gig would inherit a stage
    width from the venue it had just said it has no stage for."""
    src = SPEC.read_text()
    assert "function clearDescendants(key)" in src
    payload = src[src.index("payload: function ()"):]
    payload = payload[:payload.index("\n    },")]
    assert 'out["ovr_" + el.dataset.k] = getVal(el)' in payload, (
        "every control, visible or not")
    # Clearing happens on a CHANGE only.
    listener = src[src.index('host.addEventListener("change"'):]
    listener = listener[:listener.index("\n    });")]
    assert "clearDescendants(k)" in listener
    load = src[src.index("load: function (gig)"):]
    load = load[:load.index("\n    },")]
    assert "clearDescendants" not in load, (
        "loading a stored gig must not wipe what it stored")


def test_visibility_is_chained_not_flat():
    """Engineer details have no business showing when the engineer question
    itself is hidden for want of a PA."""
    src = SPEC.read_text()
    fn = src[src.index("function visible(key)"):]
    fn = fn[:fn.index("\n  }")]
    assert "visible(dep[0])" in fn, "it asks about its parent's parent too"


def test_the_rows_are_addressable():
    """Hiding a row needs the row, not just the control: the label beside it
    has to go too, or the panel reads as a form with gaps."""
    src = SPEC.read_text()
    assert 'data-row="\' + f[0] + \'"' in src
    assert '.gf-spec-row[data-row="' in src


def test_the_panel_syncs_on_every_entry_point():
    """Opening the panel, prefilling it from the venue, and loading a gig all
    have to leave it in the same state -- the reported bug was rows visible
    on open."""
    src = SPEC.read_text()
    for fn_name in ("function prefill()", "function syncPanel()"):
        fn = src[src.index(fn_name):]
        fn = fn[:fn.index("\n  }")]
        assert "syncDeps()" in fn, fn_name
    load = src[src.index("load: function (gig)"):]
    load = load[:load.index("\n    },")]
    assert "syncPanel()" in load, "and load goes through syncPanel"


def test_the_create_gig_page_serves_the_new_copy():
    page = (ROOT / "app/venue-create-gigs.html").read_text()
    m = re.search(r"gig-spec-overrides\.js\?v=(\d+)", page)
    assert m, "the module is cache-busted on the page that loads it"
    assert int(m.group(1)) >= 5, m.group(0)


# ── the hover text (2026-11-19) ──────────────────────────────────────────
#
# The owner: *"Edit Gig, 'This Gig's Setup', let's add hover text because
# Brittney filled this out and didn't need to."* The first real venue on the
# site completed all sixteen controls for a gig that matched its defaults.
# The checkbox label says what ticking it MEANS; it never said that leaving
# it alone is the normal answer.

def _gig_spec_row_labels():
    """The <label> elements of the `This Gig's Setup` row, parsed.

    A real parse, not a substring search: the point of the test is WHICH
    element carries the tooltip, and a grep for the sentence passes just as
    happily when it is sitting on the wrong row.
    """
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.labels, self._depth, self._cur = [], None, None

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if tag == "input" and d.get("id") == "gigSpecOn":
                self.found_checkbox = True
            if tag == "label":
                self._cur = {"attrs": d, "text": ""}
                self.labels.append(self._cur)

        def handle_data(self, data):
            if self._cur is not None:
                self._cur["text"] += data

        def handle_endtag(self, tag):
            if tag == "label":
                self._cur = None

    p = P()
    p.found_checkbox = False
    p.feed((ROOT / "app/venue-create-gigs.html").read_text())
    assert p.found_checkbox, "#gigSpecOn is gone -- this test is stale"

    # The heading label, and the one wrapping the checkbox.
    heading = [l for l in p.labels if "This Gig" in l["text"]]
    inline = [l for l in p.labels
              if "differs from my usual venue setup" in l["text"]]
    assert len(heading) == 1 and len(inline) == 1, (
        f"expected one of each label, got {len(heading)}/{len(inline)}")
    return heading[0], inline[0]


def test_the_gig_setup_toggle_explains_itself_on_hover():
    heading, inline = _gig_spec_row_labels()
    for which, lab in (("heading", heading), ("checkbox label", inline)):
        tip = lab["attrs"].get("data-tooltip", "")
        assert tip, f"no hover text on the {which}"
        low = tip.lower()
        # It has to point at where the defaults actually live -- "this is
        # optional" alone does not tell the venue what it is departing from.
        assert "venue edit" in low, f"{which}: does not name the Venue Edit page"
        # And it has to say that ticking is the exception, not the step.
        assert "only" in low, f"{which}: does not say 'only'"
        assert "differ" in low or "different" in low, (
            f"{which}: does not say the gig has to DIFFER")


def test_the_hover_text_is_not_inert():
    """`data-tooltip` shows nothing by itself.

    `gf-tooltip.js` is the delegated listener that reads it, and there is no
    `title` on these labels to fall back on, so the attribute without the
    script is the familiar silent no-op: the markup looks right, nothing
    appears on hover, and no error is raised anywhere.
    """
    page = (ROOT / "app/venue-create-gigs.html").read_text()
    assert re.search(r"gf-tooltip\.js", page), (
        "data-tooltip is read by gf-tooltip.js; without it nothing shows")
    heading, inline = _gig_spec_row_labels()
    for lab in (heading, inline):
        assert "title" not in lab["attrs"], (
            "a `title` here makes the browser draw its own box alongside "
            "ours -- gf-tooltip.js stashes and strips it for that reason, "
            "so use data-tooltip only")


def test_the_heading_shows_a_help_cursor():
    """Hover text nobody knows is there is hover text nobody reads."""
    heading, _ = _gig_spec_row_labels()
    assert "help" in heading["attrs"].get("style", ""), (
        "the heading needs cursor:help; the checkbox label keeps "
        "cursor:pointer because clicking it does something")
