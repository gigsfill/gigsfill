"""Sweeps for the bug CLASS, not the instance.

2026-11-21, the owner: *"seems like i bring something up and you say yeah
that's messed up...let's find all that now and fix."*

Fair. Nearly everything reported in this session shares one shape: **the
code looks like it does something and silently does nothing.** A button
whose handler was never written. A class the JS toggles that no stylesheet
defines. A `{{var}}` the sender forgot, mailed as braces. A splat that lost
its comma and became exponentiation. Each was invisible in review, and each
cost a user something real.

So these are sweeps, run over the whole tree, rather than tests of
particular lines. What they found when first written:

* `window._uploadVenueGigPdf` -- the gig modal's "Upload Contract PDF" file
  input called it, the venue calendar's callback said the work was "handled
  via" it, the endpoint existed and worked, and **nothing defined it**. A
  venue picked a PDF and nothing happened.
* `.page-locked` and `.blink` -- `artist.edit.js` locks the page and
  flashes the lineup block whenever a Live Band profile is incomplete.
  Neither class had a single CSS rule, on any page. The "forcing function"
  the changelog describes did nothing at all.
* `{{artists_block}}` reaching a venue verbatim, and `{{gig_id}}` inside a
  link href, when an account deletion cancelled a booked gig.
* `backend/routes/scheduler.py` -- a 3,218-line copy of the live scheduler,
  imported by nothing, 50 lines behind it, still holding the pre-2026-11-20
  pay logic that printed "$0" for an unpriced gig.

Each sweep is deliberately narrow enough to have no false positives today.
Where a sweep needs an allow-list, the list is in this file so that adding
to it is a decision somebody makes on purpose.
"""
import ast
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS = sorted(pathlib.Path(ROOT / "app/static/js").rglob("*.js"))
HTML = sorted(pathlib.Path(ROOT / "app").glob("*.html"))

# Everything the browser provides. A `window.foo()` call is only suspicious
# when `foo` is ours.
BROWSER = {
    "addEventListener", "removeEventListener", "dispatchEvent", "alert",
    "confirm", "prompt", "print", "open", "close", "focus", "blur",
    "scrollTo", "scrollBy", "scroll", "getComputedStyle", "getSelection",
    "matchMedia", "requestAnimationFrame", "cancelAnimationFrame",
    "setTimeout", "clearTimeout", "setInterval", "clearInterval", "fetch",
    "btoa", "atob", "encodeURIComponent", "decodeURIComponent",
    "postMessage", "stop", "find", "atob", "reload", "assign",
}

# Ours, called but defined nowhere, and ACCEPTED as optional. Each entry
# needs a reason: the call site must degrade visibly, not silently.
OPTIONAL_GLOBALS = {
    # admin-directory.js shows a toast on success if one exists. There is
    # no toast system on the admin pages; the action still completes and
    # the row still refreshes, so the admin is not misled about what
    # happened -- they just get no flourish.
    "showToast",
}


def _js_sources():
    """Each file with its comment-only lines dropped.

    Without this the sweep found `window.X()` -- in the comment on
    `_uploadVenueGigPdf` describing how this very sweep works. Eighth time
    in this repo that a check has matched its own prose, which is why
    `tests/test_pay_tbd.py:_js_code_lines` exists.
    """
    from tests.test_pay_tbd import _js_code_lines
    return {p: _js_code_lines(p.read_text(errors="ignore"))
            for p in JS + HTML}


# ── 1. a call with no callee ────────────────────────────────────────────
def test_no_window_function_is_called_without_being_defined():
    """The `_uploadVenueGigPdf` class. Every one of these call sites is
    guarded (`window.x && window.x()`), which is exactly why the failure is
    silent: the button works, the handler is absent, nothing says so."""
    srcs = _js_sources()
    defined = set()
    for s in srcs.values():
        defined |= set(re.findall(r"window\.([A-Za-z_]\w*)\s*=", s))
        defined |= set(re.findall(
            r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)",
            s, re.M))
        defined |= set(re.findall(
            r"\b(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?"
            r"(?:function|\()", s))

    missing = {}
    for p, s in srcs.items():
        for m in re.finditer(r"window\.([A-Za-z_]\w*)\s*\(", s):
            name = m.group(1)
            if name in BROWSER or name in OPTIONAL_GLOBALS or name in defined:
                continue
            missing.setdefault(name, set()).add(p.name)

    assert not missing, (
        "called through `window` and defined nowhere -- a button that does "
        "nothing, silently:\n" + "\n".join(
            f"  window.{k}() in {sorted(v)}" for k, v in sorted(missing.items())))


# ── 2. a class with no rule ─────────────────────────────────────────────
# Classes JS sets purely as query hooks, never for styling. Each is read
# back by `querySelector`, which is a legitimate use and needs no CSS.
HOOK_CLASSES = {
    "_rateArtistBtn", "_rateArtistPlaceholder", "_payOverrideBox",
    "gig-checkbox", "create-date-checkbox", "slot-lineup-cb", "slot-rep-cb",
    "slot-style-cb", "ob-task-row", "ext-gig-bubble", "on",
}


@pytest.mark.parametrize("cls", ["page-locked", "blink"])
def test_the_artist_editors_incomplete_profile_gate_is_visible(cls):
    """Both of these were set by `artist.edit.js` with no CSS anywhere, so
    an artist whose Live Band profile was missing its Lineup, Repertoire or
    Styles saw an ordinary page that silently refused to save. The owner
    hit the same shape with the Tribute box.

    Pinned per class, and on the page that uses them, because a rule in
    some other stylesheet would not help `artist-edit.html`."""
    js = (ROOT / "app/static/js/artist.edit.js").read_text()
    assert f'"{cls}"' in js or f"'{cls}'" in js, (
        f"artist.edit.js no longer sets .{cls}; drop it from this test")
    page = (ROOT / "app/artist-edit.html").read_text()
    assert re.search(r"[.#][\w-]*\b" + re.escape(cls) + r"\b", page), (
        f".{cls} is set by artist.edit.js and styled by nothing, so the "
        f"incomplete-profile gate is invisible again")


# ── 3. a template variable nobody supplies ──────────────────────────────
def test_no_sender_mails_a_literal_template_variable():
    """`{{artists_block}}` reached a venue as that text, and `{{gig_id}}`
    reached an artist inside a link href, on account deletion.

    Each sender's own variables dict is read out of the AST and the body is
    RENDERED with it -- rendered, because a `{{var}}` inside a
    `{{#section}}` that collapses is not a bug, and reading the body as
    text reported `pays_label` as broken when it is fine.

    Only senders whose dict is a literal can be checked this way. One that
    builds its variables dynamically, or splats them in, is skipped; those
    are covered by `test_preferred_emails_actually_send.py`'s approach of
    running the thing."""
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES
    svc = EmailService.__new__(EmailService)

    problems = []
    checked = 0
    for p in sorted(pathlib.Path(ROOT / "backend").rglob("*.py")):
        try:
            tree = ast.parse(p.read_text(errors="ignore"))
        except Exception:
            continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            kw = {k.arg: k.value for k in n.keywords if k.arg}
            key, v = kw.get("notification_type"), kw.get("variables")
            if not (isinstance(key, ast.Constant) and isinstance(v, ast.Dict)):
                continue
            if any(k is None for k in v.keys):        # ** splat
                continue
            if key.value not in TEMPLATES:
                continue
            checked += 1
            names = [k.value for k in v.keys if isinstance(k, ast.Constant)]
            out = svc.render_template(TEMPLATES[key.value]["body"],
                                      {k: "X" for k in names})
            left = sorted(set(re.findall(r"\{\{[a-z0-9_]+\}\}", out)))
            if left:
                problems.append(
                    f"  {p.relative_to(ROOT)}:{n.lineno} sends "
                    f"{key.value} and the recipient reads {left} verbatim")

    assert checked >= 5, (
        f"only {checked} literal-dict senders found; this sweep has stopped "
        f"looking at anything")
    assert not problems, "\n".join(problems)


# ── 4. a duplicate that has drifted ─────────────────────────────────────
def test_the_scheduler_has_no_stale_twin():
    """`backend/routes/scheduler.py` was a 3,218-line copy of
    `backend/scheduler.py`, imported by nothing and 50 lines behind -- it
    still held the pre-2026-11-20 pay logic that printed "$0" for an
    unpriced gig and mailed "$TBD" without stripping the dollar sign.

    Deleted rather than synced. A dead copy of a live file is the exact
    trap this codebase keeps setting for itself: CLAUDE.md already warns
    about `switchTab` being duplicated per page, and about a local copy of
    an access gate being "correct exactly until the real one is
    tightened"."""
    assert not (ROOT / "backend/routes/scheduler.py").exists(), (
        "the stale scheduler twin is back; there is one scheduler, at "
        "backend/scheduler.py")


def test_the_live_scheduler_is_the_one_the_service_runs():
    """So the test above cannot be satisfied by deleting the wrong file."""
    main = (ROOT / "backend/scheduler_main.py").read_text()
    assert "from backend.scheduler import" in main or \
           "from backend import scheduler" in main or \
           "backend.scheduler" in main, main[:400]
    assert (ROOT / "backend/scheduler.py").exists()
