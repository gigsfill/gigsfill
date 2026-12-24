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
that proof, which runs against every shipped template (69 then, 74 now).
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


@pytest.mark.skipif(not NODE, reason="node not installed")
@pytest.mark.skipif(not _HAS_JSDOM, reason="jsdom not installed (npm install jsdom)")
def test_no_template_is_missing_from_the_dropdown():
    """2026-11-19, the owner: *"all communications to users should be in
    email templates so I can always see what is going out to all the users
    of gigsfill."*

    A template that exists but is not in this hand-written `<option>` list
    is exactly as invisible as one that was never a template. 74 shipped
    and 45 were listed. `_syncSelectorWithApi` closes the gap and this
    runs it for real against the real key list.
    """
    r = subprocess.run(
        [NODE, str(ROOT / "tests" / "js"
                   / "email_template_dropdown_completeness.js")],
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


# ── row and band ordering (2026-11-16, "make everything consistent") ──

def test_every_template_is_in_canonical_row_order():
    """`tools/normalize_template_rows.py --check` is the authority. It sorts
    only consecutive runs of recognized detail rows, so an unranked row
    (`Gig Pay`, `Reason`, `Total Charged`) anchors its neighbours."""
    r = subprocess.run(
        [str(ROOT / "venv" / "bin" / "python"),
         str(ROOT / "tools" / "normalize_template_rows.py"), "--check"],
        cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _detail_sequences():
    """Each template's detail table as a list of row labels, rules included."""
    from backend.email_templates import TEMPLATES
    row = re.compile(
        r'<tr>\s*<td[^>]*>([^<>{}]{1,28}?)</td>\s*<td[^>]*>.*?</td>\s*</tr>', re.S)
    rule = re.compile(
        r'<tr>\s*<td colspan="2"[^>]*border-top[^>]*>\s*</td>\s*</tr>', re.S)
    bare = re.compile(r'^[ \t]*\{\{(slots_html|slots_table_rows)\}\}[ \t]*$', re.M)
    out = {}
    for key, tpl in TEMPLATES.items():
        body = tpl["body"]
        items = [(m.start(), m.group(1).strip()) for m in row.finditer(body)]
        items += [(m.start(), "----") for m in rule.finditer(body)]
        items += [(m.start(), "<<slots>>") for m in bare.finditer(body)]
        items.sort()
        out[key] = [l for _, l in items]
    return out


def _ranks():
    """The tool's own ORDER, so there is one definition of canonical.

    Labels inside one ORDER group share a rank on purpose: `Venue` and
    `Artist` are peers and whichever the email is ABOUT comes first --
    `payment_refunded_venue` leads with Venue, `venue_payment_charged` with
    Artist. That is the email's subject, not drift.
    """
    import tools.normalize_template_rows as N
    out = {}
    for i, group in enumerate(N.ORDER):
        for label in group:
            out[label] = i
    out["<<slots>>"] = out["<<slots_html>>"]
    return out


def test_the_lineup_row_always_follows_the_type_row():
    bad = {}
    for key, seq in _detail_sequences().items():
        if "Lineup" in seq and "Type" in seq:
            if seq.index("Type") + 1 != seq.index("Lineup"):
                bad[key] = seq
    assert not bad, f"Type and Lineup are not adjacent in {list(bad)}"


def test_styles_sits_with_type_and_lineup_not_after_the_slot_table():
    """The ask that started this: removing the duplicate Lineup row left
    Styles stranded after {{slots_html}} in two templates.

    2026-11-19: Repertoire now sits between Lineup and Styles -- the
    owner's order, *"move Repertoire above Styles"*. So the invariant is
    that Styles still follows the act-description group immediately,
    whichever row ends that group.
    """
    bad = {}
    for key, seq in _detail_sequences().items():
        if "Styles" not in seq:
            continue
        prev = "Repertoire" if "Repertoire" in seq else "Lineup"
        if seq.index(prev) + 1 != seq.index("Styles"):
            bad[key] = seq
    assert not bad, f"Styles is detached from the act group in {list(bad)}"


def test_the_detail_rows_never_run_backwards():
    """Every recognized label appears in canonical relative order. Rules are
    excluded here -- the band test below owns those."""
    ranks = _ranks()
    bad = {}
    for key, seq in _detail_sequences().items():
        got = [ranks[l] for l in seq if l in ranks]
        if got != sorted(got):
            bad[key] = [l for l in seq if l in ranks]
    assert not bad, f"rows out of canonical order: {bad}"


def test_the_amenity_block_is_in_one_order_everywhere():
    """Three orderings were in use before today -- 9 templates against 3 and
    1. A template may omit rows (Notes, Engineer); what it may not do is
    order the rows it has differently from everyone else."""
    amen = ["Notes", "Capacity", "Arrival", "Bar Tab", "Food Tab",
            "Stage", "Sound", "Engineer", "Lighting"]
    bad = {}
    for key, seq in _detail_sequences().items():
        got = [l for l in seq if l in amen]
        if len(got) < 5:
            continue
        want = [l for l in amen if l in got]
        if got != want:
            bad[key] = got
    assert not bad, f"amenity rows ordered differently: {bad}"


def test_notes_gets_its_own_band_between_two_rules():
    """The canonical three-band layout: gig details, then Notes, then the
    venue's amenities. The hold_* templates used to put Address in the
    second band and Notes in the third."""
    bad = {}
    for key, seq in _detail_sequences().items():
        if "Notes" not in seq or "Capacity" not in seq:
            continue
        i = seq.index("Notes")
        if not (i > 0 and seq[i - 1] == "----"):
            bad[key] = ("no rule before Notes", seq)
        elif seq[i + 1] != "----":
            bad[key] = ("no rule after Notes", seq)
    assert not bad, f"band layout differs: {bad}"


def test_no_table_shows_two_rules_in_a_row():
    """Two adjacent 1px rules render as a visible double line -- the thing to
    get wrong when moving a separator between bands."""
    bad = [key for key, seq in _detail_sequences().items()
           if "----,----" in ",".join(seq)]
    assert not bad, f"doubled separators in {bad}"


def test_address_is_in_the_first_band_with_the_venue():
    bad = {}
    for key, seq in _detail_sequences().items():
        if "Address" not in seq:
            continue
        before = seq[:seq.index("Address")]
        if "----" in before:
            bad[key] = seq
    assert not bad, f"Address is below a band separator in {list(bad)}"


# The labels that are deliberately NOT ranked: payment summaries, settlement
# figures and support-ticket fields, which belong after the gig details and
# whose order is the email's own business. Listed so that a RENAMED detail
# row shows up here as a new entry rather than silently escaping the
# ordering tests, which only constrain labels they recognize.
UNRANKED = {
    "Artist Payout", "Artist paid", "Category", "Door receipts",
    "Email", "Final payout", "From", "Gig Pay", "Guarantee (floor)",
    "Hours Away", "Original charge", "Original payout", "Performance Fee",
    "Platform Fee", "Reason", "Refunded", "Reversed", "Stripe refund ID",
    "Stripe reversal ID", "Subject", "Ticket #", "To", "Total",
    "Total Charged", "You Were Charged", "Your Payout",
    # 2026-11-19: what a venue owes on a charge that FAILED. "You Were
    # Charged" and "Total Charged" both say the money moved, and on
    # `venue_charge_failed_retry` it did not.
    "Amount due",
    # 2026-12-24, `tax_1099_issued`. These are the fields of Form
    # 1099-NEC, printed in the FORM's order, which is why they are here
    # rather than in the gig-detail ORDER -- a tax document has no
    # lineup, no styles and no set times, and reordering these to match
    # a gig email would make the form harder to check against the paper
    # one. "Box 1 Nonemployee Compensation" is deliberately absent: its
    # label cell is the emphasized total rather than a grey detail
    # label, so `_detail_sequences` does not read it as one of these.
    "Payer", "Payer TIN", "Recipient", "Recipient TIN", "Tax Year",
    "Gigs Performed",
}


def test_no_detail_row_label_carries_a_trailing_colon():
    """`support_ticket` had `From:` / `Category:` / `Subject:` while the other
    two templates in its family had none, and every gig-detail row in the
    system is colon-free. 2026-11-16: dropped the colons."""
    bad = {}
    for key, seq in _detail_sequences().items():
        colons = [l for l in seq if l.endswith(":")]
        if colons:
            bad[key] = colons
    assert not bad, f"labels with a trailing colon: {bad}"


def test_every_detail_row_label_is_one_we_know_about():
    """A label that is neither ranked nor listed above is either a new row
    that needs placing in the canonical order, or a typo in an existing one."""
    ranked = set(_ranks())
    seen = set()
    for seq in _detail_sequences().values():
        seen.update(l for l in seq if l != "----")
    unknown = seen - ranked - UNRANKED
    assert not unknown, (
        f"unrecognized detail-row labels: {sorted(unknown)}. Add to "
        f"tools/normalize_template_rows.py ORDER if they belong in the gig "
        f"details, or to UNRANKED here if their position is the email's own.")


def test_the_tool_still_ranks_the_rows_these_tests_rely_on():
    """The ordering tests above read the templates, so they keep passing even
    if the tool's ORDER loses an entry -- and the next person to run
    `--check` then gets told everything is fine when it is not."""
    ranks = _ranks()
    for label in ("Venue", "Artist", "Address", "Title", "Date", "Time",
                  "Pay", "Type", "Lineup", "Styles", "Notes", "Capacity",
                  "Arrival", "Bar Tab", "Food Tab", "Stage", "Sound",
                  "Engineer", "Lighting"):
        assert label in ranks, f"{label} is no longer ranked by the tool"
    # And the relative order the templates are built on.
    for a, b in (("Type", "Lineup"), ("Lineup", "Styles"), ("Styles", "Notes"),
                 ("Notes", "Capacity"), ("Address", "Date"), ("Venue", "Address")):
        assert ranks[a] < ranks[b], f"the tool no longer puts {a} before {b}"


# ── atomic placeholders: known issue 25 ───────────────────────────────

def test_text_placeholders_are_made_atomic_for_the_editor():
    """Known issue 25: styling text containing `{{venue_name}}` made the
    editor wrap a <span> around half of it, `render_template` then failed its
    literal match, and the raw placeholder went out in the email. TinyMCE 6
    treats `.mceNonEditable` as one unit in core, so a formatter cannot get
    inside one. Behavior is driven in tests/js/email_template_shield.js."""
    src = SHIELD.read_text(encoding="utf-8")
    assert "mceNonEditable" in src
    assert "data-gf-var" in src


def test_the_chip_is_visible_rather_than_hidden():
    """A placeholder the admin cannot see is worse than one they can break."""
    editor = EDITOR.read_text(encoding="utf-8")
    assert ".gf-var {" in editor, "the chip has no styling, so it reads as plain text"


def test_save_refuses_a_split_placeholder():
    src = EDITOR.read_text(encoding="utf-8")
    body = src[src.index("function _guardConditionals(body)"):]
    body = body[:body.index("function _fromEditor")]
    assert "splitPlaceholders" in body
    assert body.index("splitPlaceholders") < body.index("emptyConditionals") or \
        "if (split.length)" in body, "the split check must actually gate the save"


def test_the_refusal_says_what_to_do_about_it():
    src = EDITOR.read_text(encoding="utf-8")
    body = src[src.index("function _guardConditionals(body)"):]
    body = body[:body.index("function _fromEditor")]
    assert "literal text" in body, "the admin is not told what goes wrong"
    assert "clear its formatting" in body, "the admin is not told how to fix it"


def test_no_shipped_template_has_a_split_placeholder():
    """If one ever does, every email built from it prints the placeholder."""
    from backend.email_templates import TEMPLATES
    split = re.compile(r'\{(?:<[^>]*>|\s)*\{(?:[^{}<>]|<[^>]*>)*?\}(?:<[^>]*>|\s)*\}')
    bad = {}
    for key, tpl in TEMPLATES.items():
        for field in ("subject", "body"):
            for m in split.finditer(tpl[field] or ""):
                if "<" in m.group(0):
                    bad.setdefault(key, []).append(m.group(0)[:60])
    assert not bad, f"split placeholders: {bad}"


def test_render_template_really_does_need_an_intact_placeholder(db):
    """The premise. If substitution ever became tolerant of inline markup,
    the chips and the guard would be belt without braces."""
    from backend.email_service import EmailService
    render = EmailService(db).render_template
    out = render('{<span style="font-size:18px">{venue_name}}</span>',
                 {"venue_name": "Wolfe Canyon"})
    assert "Wolfe Canyon" not in out, (
        "render_template now tolerates a split placeholder; the guard could "
        "be relaxed, but check what it does to conditionals first")
    intact = render("{{venue_name}}", {"venue_name": "Wolfe Canyon"})
    assert "Wolfe Canyon" in intact


# ── a subject is plain text, so an HTML entity is literal text ──────────

def test_no_subject_line_carries_an_html_entity():
    """`msg['Subject'] = subject` is a plain header (`scheduler.send_email`),
    so `&rsquo;` and `&#11088;` arrive as those nine or ten characters --
    not as an apostrophe or a star.

    Found 2026-11-27 by rendering a new template's subject rather than
    only checking its variables: the body goes out as `MIMEText(..., 'html')`
    and entities there are correct, which is exactly why putting one in a
    subject looks right. Two LIVE templates had it, both review asks --
    and the review ask rides every settlement email, so every venue and
    artist paid for a night had been reading *"Leave a review &#11088;"*.

    The real character is safe: a non-ASCII subject is RFC 2047 encoded
    on flatten (`=?utf-8?b?...?=`), and two dozen subjects already rely on
    that.
    """
    import re
    from backend.email_templates import TEMPLATES
    bad = {k: v["subject"] for k, v in TEMPLATES.items()
           if re.search(r"&[a-zA-Z]{2,8};|&#\d{2,6};", v.get("subject") or "")}
    assert not bad, (
        "these subjects would mail the entity as literal text -- use the "
        "character itself: %s" % bad)


def test_the_guard_can_actually_see_an_entity():
    """Anti-vacuity: the pattern above has to match the two spellings that
    shipped, or it is a test that passes because it reads nothing."""
    import re
    pat = re.compile(r"&[a-zA-Z]{2,8};|&#\d{2,6};")
    assert pat.search("{{artist_name}}&rsquo;s offer has ended")
    assert pat.search("Leave a review &#11088;")
    assert not pat.search("Headline Act’s offer — ended ⭐")
