"""If a sender rendered a template, the `email_log` row must say which.

2026-12-28. `email_log` has recorded every outbound message since
2026-11-13, and **258 of its first 447 rows carried a NULL
`template_key`** -- so "what went out, under which template" could not be
answered for more than half the mail. That is the operational half of the
owner's 2026-11-19 rule: being able to READ what GigsFill says to people
is worth little if the log cannot say which of 103 templates a given
message came from.

**The rule here is derived, not listed.** An exemption list of thirty
hand-classified call sites is a second copy of a belief about code nobody
re-reads -- the `TEMPLATE_VARS` mistake, which came to advertise 25
variables that did not exist. So the property is computed from the source
itself:

    a send whose ENCLOSING FUNCTION renders a template
    must name a `template_key` on that send.

Operator mail (`_send_admin_alert`, the SMTP failure alert, the admin's
own test button), hand-built f-string bodies and the SMS gateway all fall
outside it automatically, because they never call a renderer. Nothing has
to be remembered, and a new sender is covered the day it is written.

**Three things this had to get right**, each of which made an earlier
version of the scan wrong by a wide margin.

**Aliased imports.** `email_dispatch` does
`from backend.email_service import _smtp_send as _bk_smtp`, and a scan
matching the literal name reports that file as having no transport calls
at all -- while it holds the single largest group of unattributed rows.
Same blindness as `test_every_notification_knows_its_side.py`'s, and the
reason this folds `import ... as` into the name set.

**Positional arguments.** `pooled_send(pool, msg, template_key, user_id)`
is called as `pooled_send(_smtp, msg, notification_type, None)` -- the key
IS passed, third and positionally. A keyword-only check called 61 sites
broken when 58 were, and would have had me "fix" three that were already
right. The index comes from `inspect.signature`, so it cannot drift from
the real parameter order.

**The helper, not just the call.** `payout_scheduler._send_html_email` had
no `template_key` parameter at all, so its 14 callers had nothing to pass.
Threading it is what let thirteen of them name their template; the
fourteenth is `_send_admin_alert`, which renders nothing.
"""

import ast
import inspect
import os
import re

import pytest


RENDERERS = re.compile(r"\b(get_template|_render_template|render_template)\s*\(")
BACKEND = os.path.join(os.path.dirname(__file__), "..", "backend")


def _transport_index():
    """`{name: positional index of template_key}`, read off the real
    signatures so a reordered parameter cannot quietly break the scan."""
    from backend.email_service import _smtp_send, pooled_send
    from backend.scheduler import send_email
    from backend.payout_scheduler import _send_html_email
    out = {}
    for fn, name in ((_smtp_send, "_smtp_send"),
                     (pooled_send, "pooled_send"),
                     (send_email, "send_email"),
                     (_send_html_email, "_send_html_email")):
        params = list(inspect.signature(fn).parameters)
        out[name] = params.index("template_key") if "template_key" in params else None
    return out


def _renders(enc, fns, lines, bodies):
    """Is this send's body a TEMPLATE's? Three signals, in order of how
    much they had to be learned.

    1. The function calls a renderer itself.
    2. It calls one ONE CALL DEEP. Needed because the real write is often
       in a helper -- the same correction
       `test_the_reminder_sweep_lets_go_of_the_lock.py` had to make when
       the write turned out to be inside `mark_sent`. Not two deep: at
       that distance almost every route reaches a renderer eventually and
       the rule stops saying anything.
    3. **It names a known template key as a literal.** This is the one
       that matters and neither of the first two found:
       `routes/gigs.py:fire_cancelled_gig_blast` calls no renderer at any
       depth -- its `render()` is a LOCAL `{{var}}` substituter, and the
       template row is fetched elsewhere -- so a mutation dropping its
       `template_key` survived twice before this signal was added. A
       function that writes `"cancelled_gig_preferred_blast"` is sending
       that template, whatever it calls to do it.

    Comments and docstrings are stripped first, because several modules
    discuss template names in prose and this repo has been bitten by that
    four times.
    """
    own = "\n".join(lines[enc[0] - 1:enc[1]])
    if RENDERERS.search(own):
        return True
    called = set(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", own))
    for name in called:
        if name in bodies and name != enc[2] and RENDERERS.search(bodies[name]):
            return True
    from backend.email_templates import TEMPLATES
    code = _code_only(own)
    for key in re.findall(r"[\"\']([a-z][a-z0-9_]{6,})[\"\']", code):
        if key in TEMPLATES:
            return True
    return False


def _code_only(src):
    """`src` with comments and docstrings gone, tolerating a fragment that
    does not parse on its own (a method body carries indentation)."""
    import textwrap
    try:
        from tests.conftest import code_only
        return code_only(textwrap.dedent(src))
    except Exception:
        return re.sub(r"#[^\n]*", "", src)


def _walk():
    """Every transport call site: (file, line, enclosing fn, names a key?,
    enclosing fn renders a template?)."""
    idx = _transport_index()
    for root, _dirs, files in os.walk(BACKEND):
        if "venv" in root:
            continue
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            path = os.path.join(root, f)
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            lines = src.splitlines()
            alias = {}
            for n in ast.walk(tree):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        if a.name in idx and a.asname:
                            alias[a.asname] = a.name
            fns = sorted((n.lineno, n.end_lineno, n.name) for n in ast.walk(tree)
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
            bodies = {nm: "\n".join(lines[a - 1:e]) for a, e, nm in fns}
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                raw = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
                real = alias.get(raw, raw)
                if real not in idx:
                    continue
                names = any(k.arg == "template_key" for k in n.keywords)
                i = idx[real]
                if not names and i is not None and len(n.args) > i:
                    names = True          # passed positionally
                enc = None
                for a, e, nm in fns:
                    if a <= n.lineno <= e and (enc is None or a > enc[0]):
                        enc = (a, e, nm)
                renders = bool(enc and _renders(enc, fns, lines, bodies))
                yield (os.path.relpath(path, BACKEND), n.lineno,
                       enc[2] if enc else "<module>", names, renders)


SITES = list(_walk())


def test_the_scan_finds_the_transports_at_all():
    """A scan that matches nothing passes every other test in this file."""
    assert len(SITES) >= 60, len(SITES)
    files = {s[0] for s in SITES}
    assert "payout_scheduler.py" in files
    assert "services/email_dispatch.py" in files, (
        "email_dispatch imports _smtp_send UNDER AN ALIAS -- if it is "
        "missing here the scan has stopped folding aliases, and the "
        "largest group of unattributed rows is invisible again")


def test_every_templated_send_names_its_template():
    bad = [f"{f}:{ln} in {fn}" for f, ln, fn, names, renders in SITES
           if renders and not names]
    assert not bad, (
        "these render a template and then log it as NULL:\n  "
        + "\n  ".join(bad))


def test_the_rule_actually_excuses_the_operator_mail():
    """The derivation has to let the exempt cases through, or the next
    person adds a hand-written list to work around it."""
    exempt = {fn for _f, _l, fn, names, renders in SITES
              if not renders and not names}
    assert "_send_admin_alert" in exempt
    assert "_alert_admin_smtp_failure" in exempt


def test_the_shared_helper_can_carry_a_key():
    """`_send_html_email` had no such parameter, so its fourteen callers
    had nothing to pass -- the rule is unsatisfiable without this."""
    from backend.payout_scheduler import _send_html_email
    assert "template_key" in inspect.signature(_send_html_email).parameters


@pytest.mark.parametrize("fn_name", ["_send_raw", "_send_raw_email"])
def test_the_raw_senders_can_carry_a_key(fn_name):
    """They are handed a finished subject and body, so only the caller
    knows the template -- `entity_users` is the live example."""
    from backend.email_service import EmailService
    assert "template_key" in inspect.signature(
        getattr(EmailService, fn_name)).parameters


def test_every_literal_key_either_names_a_template_or_labels_a_hand_built_body():
    """A key that matches no template is a typo -- UNLESS the sender built
    its body by hand.

    `scheduler.send_email`'s own comment makes that case: *"Messages built
    here are hand-assembled rather than rendered from a template row, so
    without a label they all land in the log as '—' and a showcase blast
    cannot be told from a digest."* Three keys are exactly that --
    `showcase_venue_pitch`, `showcase_venue_confirmed`,
    `artist_showcase_blast` -- and they are legitimate.

    So the exemption is DERIVED rather than listed: a key naming no
    template is allowed only where the enclosing function calls no
    renderer. A typo on a sender that really does render a template still
    fails, and a new hand-built sender needs nothing added here.
    """
    from backend.email_templates import TEMPLATES
    offenders = []
    labels = []
    for root, _dirs, files in os.walk(BACKEND):
        if "venv" in root:
            continue
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            path = os.path.join(root, f)
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            lines = src.splitlines()
            fns = sorted((n.lineno, n.end_lineno, n.name) for n in ast.walk(tree)
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                for k in n.keywords:
                    if (k.arg != "template_key"
                            or not isinstance(k.value, ast.Constant)
                            or not isinstance(k.value.value, str)):
                        continue
                    key = k.value.value
                    if key in TEMPLATES:
                        continue
                    enc = None
                    for a, e, nm in fns:
                        if a <= n.lineno <= e and (enc is None or a > enc[0]):
                            enc = (a, e, nm)
                    renders = bool(enc and RENDERERS.search(
                        "\n".join(lines[enc[0] - 1:enc[1]])))
                    where = f"{os.path.relpath(path, BACKEND)}:{n.lineno} {key!r}"
                    (offenders if renders else labels).append(where)
    assert not offenders, (
        "these render a template and then file the row under a key no "
        "template has -- a typo:\n  " + "\n  ".join(offenders))
    # The label case must still be REACHED, or the assertion above is
    # vacuous for the wrong reason.
    #
    # Note what this deliberately does NOT catch: a typo in a LABEL. A
    # mutation changing `showcase_venue_pitch` to `showcase_venue_pitchX`
    # survives, and should -- a label is free text by definition, so there
    # is nothing to check it against. The cost is one mislabelled column
    # in the admin Email Log; no delivery, preference or template lookup
    # reads it. A typo on a RENDERED key is the one that matters, and that
    # is what the assertion above covers.
    assert labels, (
        "no hand-built-body labels found; if the showcase senders changed, "
        "check this test is still looking at the right thing")
