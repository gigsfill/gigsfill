"""The admin Email Templates editor.

2026-11-16, the owner: *"templates/Email Templates...don't have enough control
over editing. removing rows, adding rows, changing row heights, etc... And, we
still have the Export All button ... are we permanently saving templates
everytime I click Save Template button ... i need a Cancel button when opening
a template ... Make sure no templates have two duplicate lines of LIneup
{{band_formats}}."*

Four asks, and one thing found while answering them that mattered more: the
editor had no `table` plugin at all, and loading a template through TinyMCE
destroyed its conditional blocks. See `tests/js/email_template_shield.js` for
that proof, which runs against all 69 shipped templates.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"
ADMIN_HTML = ROOT / "app" / "admin.html"
EDITOR = JS / "admin-templates.js"
SHIELD = JS / "email-template-shield.js"
NODE = shutil.which("node")

_HAS_JSDOM = False
if NODE:
    _HAS_JSDOM = subprocess.run(
        [NODE, "-e", "require('jsdom')"], cwd=ROOT, capture_output=True).returncode == 0


# ── the round-trip, against the real templates ────────────────────────

@pytest.mark.skipif(not NODE, reason="node not installed")
@pytest.mark.skipif(not _HAS_JSDOM, reason="jsdom not installed (npm install jsdom)")
def test_the_shield_carries_every_real_template_through_the_editor():
    r = subprocess.run([NODE, str(ROOT / "tests" / "js" / "email_template_shield.js")],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# ── more control over the table (the actual ask) ──────────────────────

def test_the_table_plugin_is_loaded():
    """Without it there is no add row, no delete row, no row height -- which
    is exactly what was missing."""
    src = EDITOR.read_text(encoding="utf-8")
    plugins = re.search(r"plugins:\s*\[([^\]]*)\]", src).group(1)
    assert "'table'" in plugins


def test_the_row_tools_are_on_the_toolbar_not_just_the_menu():
    src = EDITOR.read_text(encoding="utf-8")
    toolbar = re.search(r"toolbar:\s*((?:'[^']*'\s*\+?\s*)+)", src).group(1)
    for btn in ("tableinsertrowafter", "tableinsertrowbefore", "tabledeleterow"):
        assert btn in toolbar, f"{btn} missing from the toolbar"


def test_row_and_cell_property_dialogs_are_enabled():
    """Row height is on the row-properties dialog; without the advanced tabs
    the height field is not there at all."""
    src = EDITOR.read_text(encoding="utf-8")
    assert "table_row_advtab: true" in src
    assert "table_cell_advtab: true" in src
    assert "tablerowprops" in src


def test_the_editor_does_not_strip_the_inline_styles_templates_are_built_from():
    assert "valid_styles: false" in EDITOR.read_text(encoding="utf-8")


# ── Cancel ────────────────────────────────────────────────────────────

def test_there_is_a_cancel_button_wired_to_a_real_handler():
    html = ADMIN_HTML.read_text(encoding="utf-8")
    assert 'id="templateCancelBtn"' in html
    assert "cancelTemplateEdit()" in html
    assert "window.cancelTemplateEdit = function" in EDITOR.read_text(encoding="utf-8")


def test_cancel_closes_the_editor_rather_than_just_hiding_the_button():
    src = EDITOR.read_text(encoding="utf-8")
    body = src[src.index("window.cancelTemplateEdit = function"):]
    body = body[:body.index("window.saveCurrentTemplate = async function")]
    assert "tinymce.remove" in body, "the editor instance is left behind"
    assert "templateEmptyState" in body, "the empty state is never restored"
    assert "_currentKey = ''" in body, "a later Save would still target the old key"


def test_cancel_asks_before_throwing_away_unsaved_work():
    src = EDITOR.read_text(encoding="utf-8")
    body = src[src.index("window.cancelTemplateEdit = function"):]
    body = body[:body.index("window.saveCurrentTemplate = async function")]
    assert "_isDirty()" in body
    assert "showConfirm" in body


# ── Save already writes to disk ───────────────────────────────────────

def test_save_writes_to_disk_in_the_same_request():
    """The PUT auto-exports, so Save really is the whole operation. If this
    ever stops being true the banner below becomes a lie again."""
    import inspect
    from backend.routes.admin import update_email_template
    src = inspect.getsource(update_email_template)
    assert "_export_email_templates_to_disk(db)" in src


def test_the_banner_no_longer_tells_admin_to_export_after_every_edit():
    html = ADMIN_HTML.read_text(encoding="utf-8")
    assert "Always Export after editing" not in html
    assert "Save Template is all you need" in html


def test_export_is_still_reachable_as_a_repair():
    """Auto-export fails silently when email_templates.py is root-owned --
    that has happened -- so the manual path must not be removed."""
    html = ADMIN_HTML.read_text(encoding="utf-8")
    assert "exportAllTemplates()" in html
    assert "Re-export to disk" in html


# ── the duplicate rows the owner spotted ──────────────────────────────

def test_no_template_renders_the_lineup_row_twice():
    from backend.email_templates import TEMPLATES
    dupes = {k: v["body"].count("{{band_formats}}")
             for k, v in TEMPLATES.items() if v["body"].count("{{band_formats}}") > 1}
    assert not dupes, f"duplicate Lineup rows: {dupes}"


def test_no_template_repeats_any_identical_table_row():
    """The general form of the same bug -- the owner saw one and asked for
    the rest to be checked."""
    from backend.email_templates import TEMPLATES
    row_re = re.compile(r"(\{\{#\w+\}\})?<tr>.*?</tr>(\{\{/\w+\}\})?", re.S)
    bad = {}
    for key, tpl in TEMPLATES.items():
        rows = [m.group(0).strip() for m in row_re.finditer(tpl["body"])]
        seen = {}
        for r in rows:
            if len(r) > 40:
                seen[r] = seen.get(r, 0) + 1
        rep = [n for n in seen.values() if n > 1]
        if rep:
            bad[key] = rep
    assert not bad, f"repeated identical rows: {bad}"


# ── the save guard ────────────────────────────────────────────────────

def test_save_refuses_a_body_whose_conditionals_broke():
    """The PUT writes the database AND backend/email_templates.py in one go,
    so a bad body is on disk before anyone notices.

    The guard's BEHAVIOUR is driven in tests/js/email_template_shield.js --
    this only pins that the save path consults it, and does so before it
    builds the payload."""
    src = EDITOR.read_text(encoding="utf-8")
    body = src[src.index("window.saveCurrentTemplate = async function"):]
    assert "_guardConditionals(body)" in body
    assert body.index("_guardConditionals(body)") < body.index("const payload"), \
        "the guard must run before the payload is built"
    assert "return;" in body[body.index("_guardConditionals(body)"):body.index("const payload")], \
        "the guard's verdict is computed but the save continues anyway"


def test_the_editor_loads_content_through_the_shield():
    src = EDITOR.read_text(encoding="utf-8")
    assert "_toEditor(content" in src
    assert "_fromEditor(tinymce.get('templateBodyEditor').getContent())" in src


def test_a_failure_to_shield_blocks_the_save_rather_than_saving_raw():
    """Fail open on load, closed on save: a template shown wrong is a
    nuisance, a template saved wrong is silent data loss."""
    src = EDITOR.read_text(encoding="utf-8")
    body = src[src.index("window.saveCurrentTemplate = async function"):]
    guard = body[:body.index("const payload")]
    assert "return;" in guard and "Could not prepare the template" in guard


def test_the_shield_is_loaded_before_the_editor_that_uses_it():
    html = ADMIN_HTML.read_text(encoding="utf-8")
    assert html.index("email-template-shield.js") < html.index("admin-templates.js"), \
        "admin-templates.js would run with window.EmailTemplateShield undefined"
