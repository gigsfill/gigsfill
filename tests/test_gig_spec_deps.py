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
