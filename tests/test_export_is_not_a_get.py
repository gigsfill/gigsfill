"""The admin API's most destructive write must not be a GET.

2026-11-18. `GET /api/email-templates/export` regenerated
`backend/email_templates.py` from whatever database the process was pointed
at. That file is canonical: `_populate_email_templates()` copies it INTO the
database on every restart (CLAUDE.md, "file is canonical, DB is runtime"), so
a bad export is not a stale artifact -- it becomes the live templates at the
next restart.

As a GET it ran on anything that fetched the URL with an admin session. One
did, during a route sweep, and 3,983 lines of that file were replaced with an
unrelated database's templates. `git checkout` was the only reason it was
recoverable.

The export itself is unchanged and still wanted -- it is what keeps admin
edits from being overwritten on deploy. It is a POST now.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADMIN = ROOT / "backend/routes/admin.py"
JS = ROOT / "app/static/js/admin-templates.js"


def test_the_export_endpoint_is_a_post():
    src = ADMIN.read_text()
    i = src.index("def export_email_templates(")
    decorator = src[:i].rsplit("@router.", 1)[1]
    assert decorator.startswith('post("/api/email-templates/export")'), decorator[:60]


def test_a_get_to_that_path_writes_nothing():
    """It is still routed, so a cached admin page gets a sentence rather than
    silence -- but the handler must not touch the disk."""
    src = ADMIN.read_text()
    i = src.index("def export_email_templates_get_is_refused(")
    body = src[i:src.index("\n@router.", i)]
    assert "_export_email_templates_to_disk" not in body, (
        "the GET must not reach the writer")
    assert "405" in body


def test_only_those_two_places_call_the_writer():
    """The auto-export on PUT (which is the convention: admin edits survive a
    deploy) and the manual POST. Nothing else, and nothing on a GET."""
    src = ADMIN.read_text()
    callers = []
    for m in re.finditer(r"_export_email_templates_to_disk\(", src):
        # `async def` too: the PUT handler is one, and searching only for
        # "\ndef " attributed its call to the GET defined above it -- which
        # is how this test first "found" a hole that was not there.
        start = max(src.rfind("\ndef ", 0, m.start()),
                    src.rfind("\nasync def ", 0, m.start()))
        head = src[start:].lstrip("\n")
        head = head[len("async "):] if head.startswith("async ") else head
        callers.append(head[len("def "):head.index("(")])
    callers = [c for c in callers if c != "_export_email_templates_to_disk"]
    assert sorted(set(callers)) == ["export_email_templates", "update_email_template"], \
        sorted(set(callers))


def test_the_admin_page_sends_post():
    js = JS.read_text()
    fn = js[js.index("window.exportAllTemplates"):]
    fn = fn[:fn.index("\n  };")]
    assert "/api/email-templates/export" in fn
    assert "method: 'POST'" in fn, fn


def test_no_other_get_route_in_the_admin_api_writes_a_source_file():
    """The general rule behind the specific fix: a GET handler may not reach
    a function that writes into the repository."""
    src = ADMIN.read_text()
    # Write-shaped only: `open("/proc/meminfo")` and a log tail are reads,
    # and a GET is allowed to read anything.
    WRITERS = ("_export_email_templates_to_disk", "write_text(",
               "shutil.copy", "os.replace", "os.rename",
               "open(", )
    WRITE_MODE = re.compile(r"""open\([^)]*,\s*['"][wax]""")
    offenders = []
    for m in re.finditer(r'@router\.get\("([^"]+)"\)\ndef (\w+)', src):
        path, name = m.group(1), m.group(2)
        body = src[m.end():]
        nxt = body.find("\n@router.")
        body = body[:nxt] if nxt != -1 else body
        code = "\n".join(l for l in body.splitlines()
                         if not l.lstrip().startswith("#"))
        for w in WRITERS:
            if w == "open(":
                if WRITE_MODE.search(code):
                    offenders.append(f"GET {path} ({name}) opens a file for writing")
            elif w in code:
                offenders.append(f"GET {path} ({name}) reaches {w}")
    assert not offenders, "; ".join(offenders)
