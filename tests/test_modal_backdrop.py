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


_CHANGED = {
    "activity-center.js", "admin-directory.js", "admin-init.js",
    "artist-booked-gigs-modal.js", "artist-profile-init.js", "artist.edit.js",
    "contact-modal.js", "demo-request-modal.js", "gf-modals.js", "messages.js",
    "modals.js", "modals.preview.js", "my-artists.js", "my-venues-redesign.js",
    "onboarding-checklist.js", "public-gigs-list-modal.js", "user-affiliate.js",
    "venue-gig-details-modal.js", "venue-profile-init.js",
    "venue-stripe-payment.js", "venue.create-gigs.js", "venue.edit.js",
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


def test_an_async_modal_handler_closes_its_own_dialog():
    """Every file that hands a gf-modal button an async handler must also
    close a modal somewhere.

    Deliberately coarse -- file-level, not handler-level. A handler-level
    check would need to know which `closeAllModals()` belongs to which
    button, and the honest version of that is a DOM test per dialog. This
    catches the shape that actually shipped twice: a file whose ONLY modal
    handler is async and which closes nothing at all.
    """
    offenders = []
    for p in JS:
        src = p.read_text()
        if "showStyledModal" not in src and "showConfirm" not in src:
            continue
        code = _js_code_only(src)
        named = _async_handler_names(code)
        if not (_ASYNC_INLINE.search(code) or named):
            continue
        if "closeAllModals" in code or "_closeOne" in code:
            continue
        offenders.append("%s (async handlers: %s)"
                         % (p.name, ", ".join(named) or "inline"))
    assert not offenders, (
        "gf-modals keeps a dialog open when the handler returns a Promise "
        "and leaves the close to the handler, so these read as dead "
        "buttons:\n  " + "\n  ".join(offenders))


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
