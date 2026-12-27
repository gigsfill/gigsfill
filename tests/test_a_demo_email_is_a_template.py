"""The only emails a prospective venue ever sees were f-strings.

2026-12-26/27, finishing the owner's rule from 2026-11-19: *"all
communications to users should be in email templates so I can always see
what is going out to all the users of gigsfill."*

`routes/demo_requests.py` was the last user-facing mail in `routes/`
outside the template system, and it is the sharpest case of the rule: a
demo prospect has no account, so these are the ONLY GigsFill emails they
have ever received.

Five builders, now seven templates -- the confirmation is three, because
its flavors differ in subject AND headline AND the sentence under it, and
the owner has to be able to read each on its own.

**The theme decision was the owner's** (2026-12-27). These bodies were
dark (`#0f1419` / `#151b28`, a Jul 2026 rebrand) while every other
template is light, and CLAUDE.md states the rule they broke: *an email
body is NOT a splash page ... read in mail clients, light on purpose*.
Rather than teach `email_templates.py` a second shell, they moved into the
house one, so `_carries_its_own_shell`, the detail-row rule and the
two-canonical-buttons rule each have exactly one thing to reason about.

Four things pinned here that reading would not catch.

**The builders return `(subject, html)` now, and the call sites have to
unpack it.** A site still treating the result as a string gets a tuple
into an email body. Nine sites, so the unpacking is swept out of the AST.

**One call site RE-ASSIGNED the subject after the builder computed it**
(`p_subj = f"Your GigsFill demo is today — ..."`, two lines below the
builder that had just produced it). That makes the template's subject a
value computed and thrown away -- the same inertness as a stale `?v=` --
and no behavioral test can see it, because the discarded subject was
identical to the one it replaced.

**`_fmt_meeting_line` is SHARED with the admin emails, which stayed
dark.** Lightening it outright would have put a light panel in a dark
email; leaving it put a black slab in the middle of a white card, which is
what the first screenshot showed. It takes `light` now, and the two admin
callers pass `light=False`. Found by rendering and LOOKING, not by
reading -- there is no browser in this suite, so what is pinned here is
that the two themes do not bleed into each other.

**The composed blocks must stay unescaped and the free text must not.**
`*_html` and `*_url` are what `email_html_safe.is_safe_key()` reads;
escaping `calendar_buttons_html` mails the markup as text, which is how
`venue_address_link` shipped broken for six months, and NOT escaping the
prospect's own name or the admin's free-text message is an injection into
a real inbox.
"""

import ast
import inspect
import re

import pytest

from backend.email_templates import TEMPLATES
from backend.routes import demo_requests as D
from tests.conftest import code_only


PROSPECT_KEYS = [
    "demo_confirmed", "demo_time_changed_by_us", "demo_rebooked",
    "demo_reminder_today", "demo_declined", "demo_cancelled_by_us",
    "demo_cancel_acknowledged",
]
BUILDERS = [
    "_build_prospect_confirmation_html", "_build_prospect_reminder_html",
    "_build_decline_email_html", "_build_admin_side_cancel_email_html",
    "_build_prospect_cancel_ack_html",
]
DARK = ("#0f1419", "#151b28")

ROW = {"id": 1, "name": "Jeff Calkins", "state": "MO"}
SLOT = {"date": "2026-12-30", "time": "14:00"}
PRIOR = {"date": "2026-12-28", "time": "09:00"}
MEET = "https://meet.google.com/abc-defg-hij"
SITE = "https://gigsfill.com"


# ───────────────────────────── 1. the templates ──────────────────────────

@pytest.mark.parametrize("key", PROSPECT_KEYS)
def test_each_prospect_email_has_a_template(key):
    assert key in TEMPLATES


@pytest.mark.parametrize("key", PROSPECT_KEYS)
def test_each_carries_the_house_shell(key):
    body = TEMPLATES[key]["body"].lstrip()
    assert body.startswith('<table role="presentation"'), body[:70]
    assert "#f8f9fa" in TEMPLATES[key]["body"], "the house light ground"


@pytest.mark.parametrize("key", PROSPECT_KEYS)
def test_no_prospect_template_is_still_dark(key):
    body = TEMPLATES[key]["body"]
    for colour in DARK:
        assert colour not in body, f"{key} still carries {colour}"


@pytest.mark.parametrize("key", PROSPECT_KEYS)
def test_each_subject_is_a_real_sentence(key):
    subj = TEMPLATES[key]["subject"]
    assert subj and subj.strip() == subj
    assert "GigsFill" in subj or "demo" in subj.lower()


def test_the_three_confirmation_flavors_differ():
    """If two read the same, one of them is unnecessary -- and the owner
    cannot tell which he is editing."""
    trio = ["demo_confirmed", "demo_time_changed_by_us", "demo_rebooked"]
    subjects = {TEMPLATES[k]["subject"] for k in trio}
    assert len(subjects) == 3, subjects
    heads = set()
    for k in trio:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", TEMPLATES[k]["body"], re.S)
        assert m, f"{k} has no headline"
        heads.add(m.group(1).strip())
    assert len(heads) == 3, heads


def test_only_the_apology_flavor_apologises():
    assert "Sorry" in TEMPLATES["demo_time_changed_by_us"]["body"]
    assert "Sorry" not in TEMPLATES["demo_confirmed"]["body"]
    assert "Sorry" not in TEMPLATES["demo_rebooked"]["body"]


def test_every_confirmation_subject_carries_the_time():
    """The originals all appended the slot, and a prospect with two demo
    emails in a thread tells them apart by the time in the subject."""
    for k in ("demo_confirmed", "demo_time_changed_by_us", "demo_rebooked",
              "demo_reminder_today"):
        assert "{{slot_human}}" in TEMPLATES[k]["subject"], k


# ───────────────────────────── 2. (subject, html) ────────────────────────

@pytest.mark.parametrize("name", BUILDERS)
def test_every_builder_returns_a_pair(name):
    fn = getattr(D, name)
    args = {
        "_build_prospect_confirmation_html": (ROW, SLOT, SITE),
        "_build_prospect_reminder_html": (ROW, SLOT, "CST", SITE, MEET),
        "_build_decline_email_html": (ROW, "", SITE),
        "_build_admin_side_cancel_email_html": (ROW, None, "", SITE),
        "_build_prospect_cancel_ack_html": (ROW, SITE),
    }[name]
    out = fn(*args)
    assert isinstance(out, tuple) and len(out) == 2, type(out)
    subject, html = out
    assert isinstance(subject, str) and subject.strip()
    assert isinstance(html, str) and "<" in html


def _call_sites(fn_name):
    """Every call to `fn_name`, with the statement it sits in."""
    src = inspect.getsource(D)
    tree = ast.parse(src)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.Expr)):
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Call)
                        and getattr(sub.func, "id", None) == fn_name):
                    out.append(node)
    return out


@pytest.mark.parametrize("name", BUILDERS)
def test_every_call_site_unpacks_the_pair(name):
    """A site still treating the result as a string puts a tuple into an
    email body, and nothing else in this file would see it."""
    sites = _call_sites(name)
    assert sites, f"no call site found for {name} -- did it get renamed?"
    for node in sites:
        assert isinstance(node, ast.Assign), (
            f"{name} is called without assigning its result")
        tgt = node.targets[0]
        assert isinstance(tgt, ast.Tuple) and len(tgt.elts) == 2, (
            f"{name} result is bound to {ast.unparse(tgt)}, not a pair")


def test_the_reminder_subject_is_not_thrown_away():
    """It WAS: `p_subj` came from the builder and was then reassigned two
    lines below from an f-string. Identical text, so no behavioral test
    could see it -- the template's subject was simply never used."""
    src = code_only(inspect.getsource(D.send_pending_demo_reminders))
    assert "p_subj, p_html = _build_prospect_reminder_html" in src
    assert not re.search(r"^\s*p_subj\s*=\s*f?[\"']", src, re.M), (
        "the prospect subject is being reassigned after the template "
        "produced it")


# ───────────────────────────── 3. the mode map ───────────────────────────

@pytest.mark.parametrize("mode,key", [
    ("new", "demo_confirmed"),
    ("admin_changed", "demo_time_changed_by_us"),
    ("prospect_changed", "demo_rebooked"),
    ("something_nobody_wrote", "demo_confirmed"),
])
def test_the_mode_picks_the_template(mode, key):
    assert D.confirmation_template_key(mode) == key


def test_the_prior_time_is_struck_only_when_something_moved():
    _s, new = D._build_prospect_confirmation_html(
        ROW, SLOT, SITE, mode="new", prior_slot=PRIOR)
    assert "Was scheduled for" not in new, (
        "a first booking has nothing to strike through")
    for mode in ("admin_changed", "prospect_changed"):
        _s, html = D._build_prospect_confirmation_html(
            ROW, SLOT, SITE, mode=mode, prior_slot=PRIOR)
        assert "Was scheduled for" in html, mode


# ───────────────────────────── 4. escaping ───────────────────────────────

def test_the_prospects_own_name_is_escaped():
    _s, html = D._build_prospect_cancel_ack_html(
        {"id": 1, "name": '<b>Jeff</b>'}, SITE)
    assert "<b>Jeff</b>" not in html
    assert "&lt;b&gt;Jeff&lt;/b&gt;" in html


def test_the_admins_free_text_is_escaped():
    _s, html = D._build_admin_side_cancel_email_html(
        ROW, None, "<script>alert(1)</script>", SITE)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_a_composed_block_is_not_escaped():
    """`calendar_buttons_html` and `meeting_line_html` are real markup.
    Escaping either mails the tags as text."""
    _s, html = D._build_prospect_reminder_html(ROW, SLOT, "CST", SITE, MEET)
    assert "&lt;table" not in html, "a composed block was escaped"
    assert MEET in html, "the join link must survive"


def test_a_url_is_not_escaped():
    _s, html = D._build_prospect_confirmation_html(
        ROW, SLOT, SITE, mode="new")
    m = re.search(r'href="([^"]*reschedule=[^"]*)"', html)
    assert m, "the reschedule link is missing"
    assert "&amp;" not in m.group(1), "the link was escaped"


@pytest.mark.parametrize("builder,args", [
    ("_build_prospect_confirmation_html", (ROW, SLOT, SITE)),
    ("_build_prospect_reminder_html", (ROW, SLOT, "CST", SITE, MEET)),
    ("_build_decline_email_html", (ROW, "", SITE)),
    ("_build_admin_side_cancel_email_html", (ROW, None, "", SITE)),
    ("_build_prospect_cancel_ack_html", (ROW, SITE)),
])
def test_nothing_renders_a_literal_placeholder(builder, args):
    """An unsupplied `{{var}}` mails literal braces to a real person."""
    _s, html = getattr(D, builder)(*args)
    assert "{{" not in html, re.findall(r"\{\{\w+\}\}", html)


def test_an_empty_quote_draws_no_box():
    """A bordered box round nothing reads as a rendering fault."""
    assert D._demo_quote("") == ""
    assert D._demo_quote("   ") == ""
    assert "border-left" in D._demo_quote("something")


# ───────────────────────────── 5. the shared fragment ────────────────────

def test_the_meeting_panel_has_two_themes_that_do_not_bleed():
    light = D._fmt_meeting_line(MEET, light=True)
    dark = D._fmt_meeting_line(MEET, light=False)
    assert "#f5f3ff" in light and "#0f172a" not in light
    assert "#0f172a" in dark and "#f5f3ff" not in dark


def test_no_meeting_url_renders_nothing():
    assert D._fmt_meeting_line("") == ""


def test_the_admin_builders_ask_for_the_dark_one():
    """They stayed dark; the default is light. A missing `light=False`
    puts a white panel in a black card and nothing else would catch it."""
    for name in ("_build_admin_confirmation_html", "_build_admin_reminder_html"):
        src = code_only(inspect.getsource(getattr(D, name)))
        assert "_fmt_meeting_line(" in src, name
        assert "light=False" in src, f"{name} would render the light panel"


def test_the_admin_emails_still_build():
    """The `light` parameter went into a shared fragment, and the first
    attempt inserted it INSIDE `req_row.get("id")` -- which parses, and
    only fails when the function actually runs."""
    for out in (D._build_admin_confirmation_html(ROW, SLOT, SITE, meeting_url=MEET),
                D._build_admin_reminder_html(ROW, SLOT, SITE, MEET)):
        assert isinstance(out, str) and len(out) > 500
        assert "#0f172a" in out, "the admin emails are still dark"


# ───────────────────────────── 6. the log row ────────────────────────────

def test_every_prospect_send_names_its_template():
    """Without `template_key` the row lands in `email_log` with a NULL
    key, which is how 153 rows there became unattributable."""
    src = code_only(inspect.getsource(D))
    tree = ast.parse(src)
    missing = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "_send_email_via_smtp"):
            kws = {k.arg for k in node.keywords if k.arg}
            first = node.args[1] if len(node.args) > 1 else None
            addr = ast.unparse(first) if first is not None else ""
            # The admin sends are operator mail and exempt.
            if "admin" in addr:
                continue
            kw = next((k for k in node.keywords if k.arg == "template_key"),
                      None)
            # Present is NOT enough: `template_key=None` satisfies a
            # membership check and logs exactly the NULL this exists to
            # end. That mutation survived the first draft of this file.
            if kw is None:
                missing.append((node.lineno, addr, "absent"))
            elif isinstance(kw.value, ast.Constant) and not kw.value.value:
                missing.append((node.lineno, addr, "None"))
    assert not missing, f"prospect sends with no usable template_key: {missing}"


def test_every_template_key_passed_names_a_real_template():
    """A typo falls back SILENTLY and mails correctly, so no behavioral
    test can see it -- while the owner loses the ability to read or edit
    what went out, which is the whole point of the rule."""
    src = code_only(inspect.getsource(D))
    tree = ast.parse(src)
    named = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "_render_demo_email"
                and node.args and isinstance(node.args[0], ast.Constant)):
            named.add(node.args[0].value)
    assert named, "no literal template key found -- did the helper change?"
    unknown = sorted(k for k in named if k not in TEMPLATES)
    assert not unknown, f"keys naming no template: {unknown}"


def test_the_transport_accepts_a_template_key():
    sig = inspect.signature(D._send_email_via_smtp)
    assert "template_key" in sig.parameters


# ───────────────────────────── 7. no f-string left ───────────────────────

def test_no_prospect_builder_emits_the_dark_shell():
    src = code_only(inspect.getsource(D))
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in BUILDERS:
            seg = ast.unparse(node)
            for colour in DARK:
                assert colour not in seg, f"{node.name} still builds {colour}"


def test_the_dark_shell_survives_only_where_it_should():
    """Admin emails and `_brand_page` (a landing PAGE, deliberately dark
    since the 2026-12 splash sweep) are the exemptions. A new dark body in
    a prospect builder must redden this."""
    src = code_only(inspect.getsource(D))
    tree = ast.parse(src)
    owners = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            seg = ast.unparse(node)
            if any(c in seg for c in DARK):
                owners.add(node.name)
    unexpected = {o for o in owners
                  if "admin" not in o and o != "_brand_page"
                  and o != "_fmt_meeting_line"}
    assert not unexpected, f"unexpected dark bodies: {sorted(unexpected)}"
