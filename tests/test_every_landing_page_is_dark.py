"""The pages you land on from an email look like the rest of the site.

2026-12-06, the owner, after pressing "I can play" in a reminder email:
*"Let's make this page look like the rest of the site, black background,
everything looks nice, the buttons, etc... make sure 'I can't Play'
button does the same, check other splash pages too, just be sure they all
look good."*

These are the only GigsFill screens a person sees BEFORE signing in, and
three of the eight were still the light card the platform was built with
before it went dark: `gig_reminders` (the availability answer page he
landed on), `unsubscribe`, and `availability`. The other five had each
been darkened by hand at some point, which is exactly how three got
missed -- eight ad-hoc shells and no shared one. `services/splash_page`
is the shared one now.

TWO THINGS THIS FILE IS CAREFUL ABOUT.

**An email body is not a splash page.** Every `<table role="presentation">`
block in `routes/` and `main.py` is an EMAIL, and those stay light: they
are read in mail clients, the whole template library is built light, and
darkening one is a different decision nobody has made. The two look alike
in source -- both are HTML in a Python string -- so the sweep below
identifies a splash page by its `<body style=...>`, which an email body
in this tree never carries.

**There is no browser here**, so nothing below measures rendering. It
reads declarations: which background a `<body>` is given, whether the two
answer buttons carry the site's documented colour pairs, and whether the
light-background logo appears on a dark page. The screenshots that
confirmed the look were taken by hand against headless Chromium; a test
that claimed to check "looks good" would be claiming more than it does.
"""
import ast
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Every module that returns a browser page from an email link.
LANDING_MODULES = [
    "backend/routes/gig_reminders.py",
    "backend/routes/unsubscribe.py",
    "backend/routes/availability.py",
    "backend/routes/contact.py",
    "backend/routes/auth.py",
    "backend/routes/demo_requests.py",
    "backend/routes/me.py",
    "backend/routes/user_messages.py",
]

#: Backgrounds that mean "this is the light card we moved away from".
LIGHT_BG = re.compile(r"background:\s*#(?:f8f9fa|fff(?:fff)?|f9fafb)\b", re.I)

#: Tolerates a single-quoted attribute and a backslash-escaped one. Both
#: occur in Python string literals, and a sweep that only matched the
#: plain double-quoted form let a light card back in under a mutation --
#: which is the one thing this file exists to catch.
BODY_STYLE = re.compile(
    r"""<body\s+style=\\?["']([^"'\\]*)""", re.I)

#: HOW AN EMAIL IS TOLD FROM A PAGE, and the first version of this file
#: got it wrong. An email in this tree DOES carry a styled `<body>` --
#: `contact.py`, `auth.py` and `me.py` all open one with #f8f9fa and then
#: lay the message out in a presentation table, which is the standard
#: email shell. So the discriminator is the TABLE, not the body: if a
#: presentation table opens shortly after the `<body>`, this is an email
#: and it is light on purpose.
EMAIL_TABLE = re.compile(r"<table[^>]*role=[\"']presentation", re.I)
#: Long enough to clear a wrapper div, short enough that a page which
#: merely uses a table further down is not mistaken for an email.
EMAIL_WINDOW = 400


def _src(path):
    with open(os.path.join(ROOT, path)) as fh:
        return fh.read()


def _code_only(path):
    """Source with `#` comments stripped.

    Three of these files describe the light card they replaced, naming
    the old colours and the light-background logo. An absence assertion
    that cannot tell prose from code fails on the explanation of its own
    fix -- which is how this file first failed.
    """
    return "\n".join(ln.split("#")[0] for ln in _src(path).splitlines())


def _body_styles(path):
    """Every SPLASH-PAGE `<body style=...>`, with its 1-based line.

    Email bodies are skipped -- see `EMAIL_TABLE`.
    """
    src = _src(path)
    out = []
    for m in BODY_STYLE.finditer(src):
        after = src[m.end():m.end() + EMAIL_WINDOW]
        if EMAIL_TABLE.search(after):
            continue
        out.append((src[:m.start()].count("\n") + 1, m.group(1)))
    return out


@pytest.mark.parametrize("path", LANDING_MODULES)
def test_no_landing_page_is_still_the_light_card(path):
    """The sweep. A `<body>` with a light background is a splash page that
    was missed -- an email body never has one."""
    bad = [(ln, st) for ln, st in _body_styles(path) if LIGHT_BG.search(st)]
    assert not bad, (
        f"{path} still serves a light landing page at line(s) "
        f"{[ln for ln, _ in bad]} -- use services/splash_page")


def test_the_sweep_can_actually_see_a_body():
    """THE PRESENCE HALF.

    Eight absence assertions are vacuous if the regex stopped matching or
    the paths moved. At least one module still writes its own `<body>`
    (the five that were darkened by hand), so finding none anywhere means
    the search broke, not that the tree got cleaner.
    """
    seen = sum(len(_body_styles(p)) for p in LANDING_MODULES)
    assert seen >= 3, (
        f"the sweep found only {seen} splash-page <body> tags across "
        f"eight modules -- it is probably matching nothing")
    # And the email filter is really filtering: these three modules are
    # mostly email builders, so a discriminator that passed everything
    # through would report far more.
    raw = sum(len(BODY_STYLE.findall(_src(p)))
              for p in ("backend/routes/contact.py", "backend/routes/auth.py",
                        "backend/routes/me.py"))
    kept = sum(len(_body_styles(p))
               for p in ("backend/routes/contact.py", "backend/routes/auth.py",
                         "backend/routes/me.py"))
    assert raw > kept, (
        f"the email filter dropped nothing ({raw} bodies, {kept} kept) -- "
        f"an email body would then read as a light landing page")


def test_emails_are_left_alone():
    """The other direction, and the one that would be expensive to get
    wrong: the email templates are LIGHT on purpose and a sweep that
    darkened them would be a platform-wide regression nobody asked for.
    """
    src = _src("backend/email_templates.py")
    assert "background:#f8f9fa" in src or "background: #f8f9fa" in src, (
        "the email templates lost their light shell -- emails are read in "
        "mail clients and were never part of the dark-site change")


# ── the shared shell itself ──────────────────────────────────────────────

def test_the_shell_is_dark_and_uses_the_sites_own_tokens():
    from backend.services import splash_page as sp
    page = sp.html("T", "<h1>Hi</h1>")
    assert f"background:{sp.BG}" in page, page[:400]
    assert sp.CARD == "#151b28", "the card drifted from the site's --card"
    assert sp.TEXT == "#f8fafc", "the text drifted from the site's --text"
    # `color-scheme: dark` so the browser's own scrollbars and form
    # controls follow, instead of drawing light chrome on a dark page.
    assert "color-scheme:dark" in page.replace(" ", ""), page[:400]


def test_the_shell_carries_the_dark_logo():
    """`gigsfill-logo_light.png` is the variant drawn FOR a light
    background -- `availability` was serving it, which on a dark card is
    the one mistake in this area somebody will actually see."""
    from backend.services import splash_page as sp
    page = sp.html("T", "")
    assert "/app/static/img/gigsfill-logo.png" in page
    assert "_light.png" not in page
    for path in ("backend/routes/availability.py",
                 "backend/routes/unsubscribe.py",
                 "backend/routes/gig_reminders.py"):
        assert "gigsfill-logo_light.png" not in _code_only(path), (
            f"{path} puts the light-background logo on a dark page")


def test_the_shell_is_a_real_page_and_escapes_its_title():
    from backend.services import splash_page as sp
    page = sp.html('Bad "quote" & <script>', "<h1>x</h1>")
    assert page.startswith("<!doctype html>")
    assert "<script>" not in page.split("</head>")[0].replace(
        '<link rel="stylesheet"', ""), "an unescaped title reached the head"
    assert "&lt;script&gt;" in page


def test_it_works_at_phone_width():
    """These arrive from an email, usually on a phone. No layout engine
    here, so this reads the declarations that make it work."""
    from backend.services import splash_page as sp
    page = sp.html("T", "")
    assert 'name="viewport"' in page
    assert "max(16px,env(safe-area-inset-left))" in page, (
        "the card can touch the edge of a phone screen")
    # The two answers must WRAP rather than one hanging off the edge.
    assert "flex-wrap:wrap" in page


# ── the two answer buttons ───────────────────────────────────────────────

def test_the_two_answers_keep_the_sites_documented_pairs():
    """CLAUDE.md: #10b981 carries BLACK and #ef4444 carries WHITE -- the
    calendar's own pair. The restyle changed the geometry, and must not
    have changed these."""
    from backend.services import splash_page as sp
    assert (sp.GREEN, sp.ON_GREEN) == ("#10b981", "#000000")
    assert (sp.RED, sp.ON_RED) == ("#ef4444", "#ffffff")
    from backend.services import venue_lineup as vl
    assert (vl.ANSWER_YES, vl.ON_YES) == (sp.GREEN, sp.ON_GREEN), (
        "the email's answer colours drifted from the landing page's")
    assert (vl.ANSWER_NO, vl.ON_NO) == (sp.RED, sp.ON_RED)


def test_both_answer_buttons_are_the_same_button():
    """The owner's words: *"make sure 'I can't Play' button does the
    same"*. One geometry, two colours -- a difference in SIZE between the
    two reads as one of them being the real answer.
    """
    import backend.routes.gig_reminders as gr
    from backend.services import splash_page as sp
    from backend.services import venue_lineup as vl
    yes = gr._answer_form("tok", "yes", vl.ANSWER_YES_LABEL,
                          vl.ANSWER_YES, vl.ON_YES)
    no = gr._answer_form("tok", "no", vl.ANSWER_NO_LABEL,
                         vl.ANSWER_NO, vl.ON_NO)
    for frag in (yes, no):
        assert sp.BTN in frag, f"a button does not use the shared geometry: {frag}"
    # Identical but for the colours and the label.
    strip = lambda h: (h.replace(vl.ANSWER_YES, "C").replace(vl.ANSWER_NO, "C")
                        .replace(vl.ON_YES, "F").replace(vl.ON_NO, "F")
                        .replace(vl.ANSWER_YES_LABEL, "L")
                        .replace(vl.ANSWER_NO_LABEL, "L")
                        .replace('value="yes"', 'value="A"')
                        .replace('value="no"', 'value="A"'))
    assert strip(yes) == strip(no), (
        f"the two answers differ by more than colour and label:\n{strip(yes)}"
        f"\n{strip(no)}")


def test_a_button_is_big_enough_for_a_thumb():
    from backend.services import splash_page as sp
    m = re.search(r"min-height:(\d+)px", sp.BTN)
    assert m and int(m.group(1)) >= 44, (
        f"the buttons are below the 44px touch target: {sp.BTN}")
    assert "box-sizing:border-box" in sp.BTN, (
        "without border-box the padding is added to min-height, so the "
        "declared size is not the rendered one")


# ── the three converted pages really use the shell ───────────────────────

@pytest.mark.parametrize("path", [
    "backend/routes/gig_reminders.py",
    "backend/routes/unsubscribe.py",
    "backend/routes/availability.py",
])
def test_the_three_converted_pages_go_through_the_shell(path):
    """Read from the AST so a mention in a comment does not count as a
    use -- all three of these files discuss the change at length."""
    tree = ast.parse(_src(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if "splash_page" in node.module:
                names.update(a.asname or a.name for a in node.names)
            if node.module.endswith("services"):
                names.update(a.asname or a.name for a in node.names
                             if a.name == "splash_page")
    assert names, f"{path} no longer imports the shared shell"
