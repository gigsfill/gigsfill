"""A link this codebase builds must point at something that exists.

The sibling of test_every_api_call_reaches_a_route.py, one layer out: not
"does the fetch reach a route" but "does the LINK reach a page". The cost is
higher here, because these links are reached by somebody who was sent one --
an email, or the way back from an error page -- so a 404 lands on a person who
already needed help.

Found 2026-12-16: `self_pay_billing._invoice_vars` set both `billing_url` and
`payments_url` to https://gigsfill.com/app/venue-payments.html, a page that
has NEVER existed. Payments is a TAB on the venue calendar -- the same shape
as Email Center and Showcases -- and three sibling senders already built it
correctly (venue_digest, showcase_booking, routes/gigs' suspension notice).
It is the one-of-N-call-sites tell with N-1 right. Worst on
`self_pay_invoice_failed`, whose entire message is "your card did not go
through, go fix it".

Related and deliberately NOT merged in: the artist-calendar links must also
NAME THE ACT, which is tests/test_the_calendar_link_names_the_act.py. A page
that exists and bounces you to the login screen is a different failure from a
page that 404s, and conflating them would let one exemption list excuse both.
"""

import ast
import os
import re

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(REPO, "app")
BACKEND = os.path.join(REPO, "backend")

# A path fragment that only LOOKS like one of ours. apps.apple.com's Teams
# listing is literally .../us/app/microsoft-teams/id1113153706, so a bare
# "/app/..." match reports it as a missing page every single run.
FOREIGN_HOSTS = ("apps.apple.com", "play.google.com", "teams.live.com",
                 "meet.google.com", "calendar.google.com", "stripe.com",
                 "zoho.com", "facebook.com", "google.com")


def _py_files():
    for root, dirs, files in os.walk(BACKEND):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in sorted(files):
            if fn.endswith(".py"):
                yield os.path.join(root, fn)


def _front_files():
    for root, dirs, files in os.walk(APP):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for fn in sorted(files):
            if fn.endswith((".js", ".html")):
                yield os.path.join(root, fn)


def _python_code_only(path):
    """Source with comments AND docstrings blanked, line numbers preserved.

    This repo's oldest sweep trap: several modules discuss a removed URL in
    prose on purpose, and `"x" not in src` catches the explanation of the fix.
    Recorded four times in CLAUDE.md.
    """
    src = open(path, encoding="utf-8", errors="replace").read()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src
    lines = src.split("\n")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef,
                             ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                for i in range(body[0].lineno - 1, body[0].end_lineno):
                    lines[i] = ""
    return "\n".join("" if l.lstrip().startswith("#") else l for l in lines)


def _frontend_code_only(path):
    src = open(path, encoding="utf-8", errors="replace").read()
    src = re.sub(r"<!--.*?-->",
                 lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)
    return "\n".join("" if l.lstrip().startswith(("//", "*", "/*")) else l
                     for l in src.split("\n"))


_PAGE = re.compile(r"/app/(?!static/)([A-Za-z0-9_\-/]+\.html)")


def _page_links(read, files):
    """(page, file, line) for every /app/<something>.html a file builds."""
    out = []
    for path in files:
        code = read(path)
        for m in _PAGE.finditer(code):
            start = max(0, m.start() - 60)
            if any(h in code[start:m.start()] for h in FOREIGN_HOSTS):
                continue
            out.append((m.group(1),
                        os.path.relpath(path, REPO),
                        code[:m.start()].count("\n") + 1))
    return out


@pytest.fixture(scope="module")
def links():
    return (_page_links(_python_code_only, list(_py_files())),
            _page_links(_frontend_code_only, list(_front_files())))


def test_the_scan_found_the_links(links):
    """Presence half.

    Both assertions below are absences and pass for free over an empty scan.
    If the regex, the foreign-host filter or either comment stripper breaks,
    this is what says so rather than a green run that read nothing.
    """
    backend_links, frontend_links = links
    assert len(backend_links) >= 25, (
        f"only {len(backend_links)} /app/*.html links found in backend/ -- "
        "the scanner is probably broken and the sweep below is vacuous")
    assert len(frontend_links) >= 25, (
        f"only {len(frontend_links)} /app/*.html links found in app/")
    pages = {p for p, _, _ in backend_links}
    assert len(pages) >= 15, f"only {len(pages)} distinct pages linked"
    # the two an act and a venue cannot do without
    assert "artist-book-gigs.html" in pages
    assert "venue-create-gigs.html" in pages


def test_every_backend_link_points_at_a_page_that_exists(links):
    backend_links, _ = links
    missing = [(p, f, l) for p, f, l in backend_links
               if not os.path.exists(os.path.join(APP, p))]
    assert not missing, (
        "the backend builds a link to a page that does not exist:\n"
        + "\n".join(f"  {f}:{l}  ->  /app/{p}" for p, f, l in missing))


def test_every_frontend_link_points_at_a_page_that_exists(links):
    _, frontend_links = links
    missing = [(p, f, l) for p, f, l in frontend_links
               if not os.path.exists(os.path.join(APP, p))]
    assert not missing, (
        "the frontend links to a page that does not exist:\n"
        + "\n".join(f"  {f}:{l}  ->  /app/{p}" for p, f, l in missing))


def test_the_invoice_emails_point_at_the_payments_tab():
    """The specific regression, pinned where it broke.

    Not covered by the sweep above once the URL is correct: a future edit
    could point these at an existing-but-wrong page (the venue profile, say)
    and every path assertion would still pass. It also pins the venue_id,
    because venue-create-gigs.html errors out without one -- an existing page
    that bounces is the other failure this family produces.
    """
    import backend.services.self_pay_billing as spb

    url = spb._payments_url(41)
    assert "/app/venue-create-gigs.html" in url, url
    assert "venue_id=41" in url, f"the venue_id is not optional: {url}"
    assert "tab=payments" in url, url
    assert "venue-payments.html" not in url

    src = _python_code_only(os.path.join(BACKEND, "services/self_pay_billing.py"))
    assert "venue-payments.html" not in src, (
        "venue-payments.html is back in live code; it has never existed")
    # and the host is not hardcoded any more -- this module was the only
    # sender naming gigsfill.com literally, so a staging run mailed prod links
    assert "https://gigsfill.com/app/" not in src, (
        "resolve the site through email_service.site_base_url(), not a literal")
