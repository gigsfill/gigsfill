"""No modal closes on a backdrop click.

Reported 2026-10-08: a venue opened the Venue Gig Details modal, clicked
outside it by mistake, and the modal vanished. Across the app this pattern
was everywhere — 28 sites in 22 files — and in a modal holding typed input or
something the user was mid-way through reading, one stray click threw it away
with no warning and no undo.

The listeners are kept rather than deleted: a backdrop click must still be
swallowed, or it falls through to whatever sits underneath, which is how one
misclick ended up dismissing two things.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = sorted((ROOT / "app" / "static" / "js").glob("*.js"))


def test_no_backdrop_click_closes_a_modal():
    offenders = []
    pat = re.compile(r"\w+\.target\s*===\s*(?:overlay|modal|this)\s*\)\s*(?!\s*\w+\.stopPropagation)")
    for p in JS:
        for m in pat.finditer(p.read_text()):
            line = p.read_text()[:m.start()].count("\n") + 1
            offenders.append(f"{p.name}:{line}")
    assert not offenders, offenders


def test_the_backdrop_click_is_still_swallowed():
    """Deleting the listener instead would let the click reach whatever is
    underneath the overlay."""
    n = sum(p.read_text().count("stopPropagation") for p in JS)
    assert n >= 20, f"only {n} guards found"


def test_every_modal_still_has_a_way_out():
    """Removing backdrop dismiss from a modal with no close control would
    trap the user in it."""
    trapped = []
    for p in JS:
        s = p.read_text()
        if "target === overlay" not in s and "target === modal" not in s:
            continue
        has_close = re.search(r"aria-label=.Close|&times;|✕|×|Cancel|closeBtn|[Cc]lose\(", s)
        has_esc = "Escape" in s
        if not (has_close or has_esc):
            trapped.append(p.name)
    assert not trapped, trapped


def test_the_details_modal_unbinds_its_escape_handler():
    """It was removed only inside the Escape branch, so closing by any other
    route left the listener attached — one more per open, each holding a
    closure over a modal that no longer exists."""
    s = (ROOT / "app" / "static" / "js" / "venue-gig-details-modal.js").read_text()
    fn = s[s.index("function _closeModal"):][:500]
    assert "removeEventListener('keydown'" in fn


def test_changed_scripts_carry_a_cache_buster():
    """nginx serves /app/ with max-age=86400, so an edited file referenced
    without ?v= is invisible to every returning browser for a day — the fix
    would simply not arrive."""
    for html in (ROOT / "app").glob("*.html"):
        s = html.read_text()
        for m in re.finditer(r'/app/static/js/([\w.\-]+\.js)(\?v=\d+)?"', s):
            if m.group(1) in ("security.js", "event-delegate.js"):
                continue  # never modified here
            assert m.group(2) or m.group(1) not in _CHANGED, \
                f"{html.name}: {m.group(1)} has no cache-buster"


# 2026-12-28: `artist-profile-init.js`, `venue-profile-init.js` and
# `modals.preview.js` were DELETED -- loaded by no page, no dynamic
# injection, 76 KB between them. Two were near-duplicates of live
# renderers, which is how a stale pointer in CLAUDE.md and in
# `_resolve_booking_contact`'s docstring sent a reader to edit the
# dead copy. Their entries here went with them.
_CHANGED = {
    "activity-center.js", "admin-directory.js", "admin-init.js",
    "artist-booked-gigs-modal.js", "artist.edit.js",
    "contact-modal.js", "demo-request-modal.js", "gf-modals.js",
    "gig-modal.js", "messages.js",
    "modals.js", "my-artists.js", "my-venues-redesign.js",
    "onboarding-checklist.js", "public-gigs-list-modal.js", "user-affiliate.js",
    "venue-gig-details-modal.js", "venue-payment-guard.js", "venue-stripe-payment.js",
    "venue.create-gigs.js", "venue.edit.js",
}


# ── an async button handler must close its own dialog ───────────────────────
# Reported 2026-11-21: *"button not working, modal should close after
# clicking"* on "Take Back This Date?". The button worked -- the withdrawal
# and the calendar refresh both happened -- but the confirmation never left,
# so from the artist's side nothing had happened at all.
#
# `gf-modals._buildModal` keeps the dialog OPEN when a button handler returns
# a Promise. That is deliberate and load-bearing: a handler doing inline
# validation (contract signing) needs the body it is writing into to still be
# on screen, and closing on click once raced an async save into a dialog that
# had already gone. The cost is that the handler now owns the close, and an
# `async` handler that forgets reads exactly like a dead button.
#
# Two files had forgotten, in the same week, neither of them aware of the
# other: `gig-modal._gmUnmarkAvailable` and `calendar-subscribe.doReset`.

_ASYNC_INLINE = re.compile(r"(?:onClick|action)\s*:\s*async\b")
_NAMED = re.compile(r"(?:onClick|action)\s*:\s*([A-Za-z_$][\w$]*)\s*[,}]")


def _js_code_only(src: str) -> str:
    """Source with comments stripped, so this check cannot match its own
    prose -- nine checks in this repo have."""
    out, i, n = [], 0, len(src)
    while i < n:
        two = src[i:i + 2]
        if two == "//":
            j = src.find("\n", i)
            i = n if j == -1 else j
        elif two == "/*":
            j = src.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


def _async_handler_names(code: str):
    """Handler names passed to a gf-modal button that are declared async."""
    names = []
    for m in _NAMED.finditer(code):
        nm = m.group(1)
        if re.search(r"(?:const|let|var)\s+" + re.escape(nm) + r"\s*=\s*async\b", code) \
           or re.search(r"async\s+function\s+" + re.escape(nm) + r"\b", code):
            names.append(nm)
    return sorted(set(names))


def _brace(code, i):
    """The block starting at `code[i] == '{'`, to its matching brace.

    Fixed windows and def-to-def slices widen or truncate silently
    (CLAUDE.md); every body this check reads is brace-matched.
    """
    d = 0
    for k in range(i, len(code)):
        if code[k] == "{":
            d += 1
        elif code[k] == "}":
            d -= 1
            if d == 0:
                return code[i:k + 1]
    return code[i:]


def _paren(code, i):
    d = 0
    for k in range(i, len(code)):
        if code[k] == "(":
            d += 1
        elif code[k] == ")":
            d -= 1
            if d == 0:
                return code[i:k + 1]
    return code[i:]


def _split_args(arglist):
    """Top-level arguments of an already-sliced `(...)`."""
    out, depth, cur, quote = [], 0, "", None
    for c in arglist[1:-1]:
        if quote:
            cur += c
            if c == quote:
                quote = None
            continue
        if c in "\"'`":
            quote = c
            cur += c
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        cur += c
    out.append(cur)
    return [x.strip() for x in out]


_ASYNC_DEF = (
    r"async\s+function\s+%s\s*\(",
    r"(?:const|let|var)\s+%s\s*=\s*async\s*(?:function\s*)?\(",
    r"%s\s*=\s*async\s*(?:function\s*)?\(",
)


def _async_body(code, name):
    """The body of `name` if it is declared async in this file, else None."""
    for pat in _ASYNC_DEF:
        m = re.search(pat % re.escape(name), code)
        if not m:
            continue
        p = code.index("(", m.end() - 1)
        at = code.find("{", p + len(_paren(code, p)))
        if at != -1:
            return _brace(code, at)
    return None


_CLOSES = re.compile(r"closeAllModals|_closeOne|closeModal|_shutDialog"
                     r"|location\.reload|gfmClose")
_NOT_A_CALL = {"if", "for", "while", "switch", "catch", "function", "return",
               "await", "typeof", "fetch", "parseInt", "parseFloat", "String",
               "Number", "JSON", "Promise", "setTimeout"}


def _closes(code, body, depth=0):
    """Does this handler body close a dialog, directly or one call down?

    One level, because the honest shape in this repo is a thin handler that
    awaits a module function which closes (`series-hold-modal`'s Decline
    All). Two levels would wander far enough to match anything.
    """
    if body is None:
        return False
    if _CLOSES.search(body):
        return True
    if depth >= 1:
        return False
    for m in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*\(", body):
        nm = m.group(1)
        if nm in _NOT_A_CALL:
            continue
        if _closes(code, _async_body(code, nm), depth + 1):
            return True
    return False


def _async_handler_sites(code):
    """(name, body, offset) for every async handler a gf-modal can fire.

    THREE shapes, because the file-level check this replaced saw only two
    and the third is what shipped broken on 2026-11-25: `showConfirm`'s
    third POSITIONAL argument. `_gmRevokeOffer` passed
    `() => _gmRevokeNow(...)` there -- no `onClick:` key anywhere near it,
    so neither regex ever looked at it.
    """
    sites = []
    for m in re.finditer(r"(?:onClick|action)\s*:\s*async\s*"
                         r"(?:function\s*[\w$]*\s*)?\(", code):
        p = code.index("(", m.end() - 1)
        at = code.find("{", p + len(_paren(code, p)))
        sites.append(("inline", _brace(code, at) if at != -1 else None, m.start()))
    for m in _NAMED.finditer(code):
        body = _async_body(code, m.group(1))
        if body is not None:
            sites.append((m.group(1), body, m.start()))
    for m in re.finditer(r"\bshowConfirm\s*\(", code):
        args = _split_args(_paren(code, m.end() - 1))
        if len(args) < 3:
            continue
        h = args[2]
        named = re.fullmatch(r"(?:\(\s*\)\s*=>\s*)?([A-Za-z_$][\w$]*)"
                             r"\s*(?:\([^()]*\))?", h)
        if named:
            body = _async_body(code, named.group(1))
            if body is not None:
                sites.append((named.group(1), body, m.start()))
        elif h.lstrip().startswith("async"):
            at = h.find("{")
            sites.append(("inline-positional",
                          _brace(h, at) if at != -1 else None, m.start()))
    return sites


# A handler here legitimately leaves the dialog up. Each one needs a reason,
# because "it is in the list" is how the thing the list exists to catch gets
# in. Empty on purpose -- nothing qualifies today.
_MAY_STAY_OPEN = {}


def test_an_async_modal_handler_closes_its_own_dialog():
    """Per HANDLER, not per file.

    The file-level version this replaced said so in its own docstring and
    was wrong about the cost: `gig-modal.js` contains `closeAllModals` in
    `_gmUnmarkAvailable`, so the file passed while `_gmRevokeNow` -- added
    to the same file three days later -- closed nothing at all. The venue
    reported it as *"popup was clicked but didnt go away so dont know if it
    worked"*; the journal has the 200, then a second POST seven seconds
    later answered 404, because they pressed it again.

    Six more handlers were in that state when this check was tightened, in
    five files, two of them on the page the report came from.
    """
    offenders = []
    for p in JS:
        src = p.read_text()
        if "showStyledModal" not in src and "showConfirm" not in src:
            continue
        code = _js_code_only(src)
        for name, body, at in _async_handler_sites(code):
            if _MAY_STAY_OPEN.get((p.name, name)):
                continue
            if not _closes(code, body):
                line = code[:at].count("\n") + 1
                offenders.append("%s:~%d  %s" % (p.name, line, name))
    assert not offenders, (
        "gf-modals keeps a dialog open when the handler returns a Promise "
        "and leaves the close to the handler, so these read as dead "
        "buttons:\n  " + "\n  ".join(sorted(offenders)))


def test_the_positional_shape_is_actually_inspected():
    """The check above is only as good as its third shape.

    A `showConfirm(title, msg, handler)` handler has no `onClick:` key, and
    that is exactly where the 2026-11-25 bug lived. If this ever stops
    finding the revoke handler, the sweep has gone blind again and would
    pass an empty room.
    """
    code = _js_code_only((ROOT / "app" / "static" / "js" / "gig-modal.js").read_text())
    found = [n for n, _b, _a in _async_handler_sites(code) if n == "_gmRevokeNow"]
    assert found, ("the positional showConfirm handler is no longer being "
                   "collected -- the sweep cannot see the shape it exists for")


def test_the_revoke_dialog_under_node():
    """The behavioral half, and it runs the REAL `gf-modals.js`.

    The static sweep above has now been fooled twice -- once by being
    file-level, once by not reading `showConfirm`'s positional argument --
    and every other dialog suite in this repo installs a `showConfirm`
    stub, which is a second opinion about the one contract under test. So
    this drives the real dialog, the real `_closeOne`, and the real
    `gf-lineup-row` labels, and its last check fails if `_buildModal` ever
    stops keeping a promise-returning handler open, which would make the
    rest of the file vacuously green.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "a_revoked_offer_closes_its_dialog.js")],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_two_handlers_that_shipped_broken_close_first():
    """Named, because the file-level check above would also pass if these
    closed somewhere unrelated. Both close BEFORE their first `await`: the
    failure path opens its own dialog, and stacking that on a confirmation
    still on screen is the second half of the same bug.
    """
    # Anchored on the DEFINITION, not the name: `_gmUnmarkAvailable` appears
    # first in an onclick string further up the file, and a window starting
    # there measures the wrong function entirely.
    checks = [
        ("gig-modal.js", "window._gmUnmarkAvailable =",
         "_gmUnmarkAvailable", "closeAllModals"),
        ("calendar-subscribe.js", "var doReset = async",
         "doReset", "closeAllModals"),
        # 2026-11-25. Reached through `showConfirm`'s positional third
        # argument, and it writes its status into `#gigRosterStatus`, which
        # sits in the panel BEHIND the confirmation -- so every word it said
        # landed where the venue could not see it.
        ("gig-modal.js", "async function _gmRevokeNow",
         "_gmRevokeNow", "closeAllModals"),
        ("messages.js", "function _askThenDelete",
         "_askThenDelete", "closeAllModals"),
    ]
    bad = []
    for fname, anchor, fn, needle in checks:
        code = _js_code_only((ROOT / "app" / "static" / "js" / fname).read_text())
        at = code.find(anchor)
        if at == -1:
            bad.append("%s: %s is gone" % (fname, fn))
            continue
        body = code[at:at + 1400]
        close_at = body.find(needle)
        await_at = body.find("await ")
        if close_at == -1:
            bad.append("%s: %s never closes its dialog" % (fname, fn))
        elif await_at != -1 and close_at > await_at:
            bad.append("%s: %s closes only after its first await -- the "
                       "dialog stays up through the request" % (fname, fn))
    assert not bad, bad
