"""The Content-Security-Policy is written twice, and only one of them runs.

`backend/main.py` builds a CSP and sets it on every response. nginx sets its
own, hand-copied into `set $CSP` in the vhost — and **nginx's is the one a
browser sees**: `location /` does `proxy_hide_header Content-Security-Policy`
and re-adds the vhost's, while `/` and `/app/` are served from disk by nginx
without the app being involved at all.

So the app's copy is what a developer sees against `:8001` and the vhost's is
what production enforces. They drifted for months: the Instagram / TikTok /
Vimeo / Facebook hosts added to `main.py` in Jul 2026 were never copied over,
so those embeds were blocked in production while every local test passed. The
vhost's own comment records it.

Until 2026-12-18 the vhost was tracked nowhere. `scripts/nginx-gigsfill.conf`
is the copy in git, and this test compares the two directive by directive.

Two things it deliberately does NOT do. It does not import `backend.main` —
that runs `ensure_database()` at module level, a full schema migration — so
the app's CSP is read out of the AST. And when the live vhost is readable it
is compared to the tracked copy as well, because a tracked file that has
fallen behind the droplet is the same failure one level out.
"""
import ast
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "backend" / "main.py"
VHOST_TRACKED = ROOT / "scripts" / "nginx-gigsfill.conf"
VHOST_LIVE = Path("/etc/nginx/sites-available/gigsfill")


# ── readers ────────────────────────────────────────────────────────

def _csp_from_main():
    """Pull `csp = "; ".join([...])` out of main.py without importing it.

    Every element is a string literal or an implicit concatenation of them,
    so `literal_eval` resolves the list exactly as Python would at runtime.
    An f-string or a variable in there would raise, which is the right
    outcome: this test could no longer claim to know what the app sends.
    """
    tree = ast.parse(MAIN.read_text())
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "csp" for t in node.targets):
            continue
        call = node.value
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "join"):
            continue
        sep = ast.literal_eval(call.func.value)
        parts = ast.literal_eval(call.args[0])
        found.append(sep.join(parts))
    assert len(found) == 1, (
        f"expected exactly one `csp = ...join([...])` in {MAIN.name}, found {len(found)}. "
        "If the CSP moved or is now built another way, this test is reading the wrong "
        "thing and must be repointed rather than deleted."
    )
    return found[0]


def _csp_from_vhost(text):
    m = re.search(r'set\s+\$CSP\s+"([^"]+)"', text)
    assert m, "no `set $CSP \"...\"` in the vhost"
    return m.group(1)


def _directives(csp):
    out = {}
    for part in csp.split(";"):
        part = part.strip()
        if not part:
            continue
        bits = part.split()
        assert bits[0] not in out, f"directive {bits[0]!r} appears twice"
        out[bits[0]] = sorted(bits[1:])
    return out


# ── the comparison ─────────────────────────────────────────────────

def test_the_app_and_nginx_send_the_same_csp():
    app = _directives(_csp_from_main())
    ngx = _directives(_csp_from_vhost(VHOST_TRACKED.read_text()))

    only_app = sorted(set(app) - set(ngx))
    only_ngx = sorted(set(ngx) - set(app))
    assert not only_app, (
        f"directive(s) in backend/main.py but NOT in the nginx vhost: {only_app}. "
        "nginx's CSP is the one a browser gets, so whatever this allows is blocked "
        "in production while passing every local test against :8001."
    )
    assert not only_ngx, (
        f"directive(s) in the nginx vhost but NOT in backend/main.py: {only_ngx}"
    )

    for name in sorted(app):
        assert app[name] == ngx[name], (
            f"{name} differs.\n"
            f"  backend/main.py : {app[name]}\n"
            f"  nginx vhost     : {ngx[name]}\n"
            f"  only in main.py : {sorted(set(app[name]) - set(ngx[name]))}\n"
            f"  only in nginx   : {sorted(set(ngx[name]) - set(app[name]))}\n"
            "Mirror the change into scripts/nginx-gigsfill.conf AND the live file at "
            "/etc/nginx/sites-available/gigsfill (nginx -t, then reload)."
        )


def test_the_csp_is_actually_substantial():
    """Presence half: two empty policies agree with each other.

    An absence assertion with nothing to compare is the shape of a test that
    passes because its reader broke, not because the thing is right.
    """
    app = _directives(_csp_from_main())
    for required in ("default-src", "script-src", "style-src", "frame-src",
                     "object-src", "base-uri", "form-action"):
        assert required in app, f"{required} missing from the app CSP entirely"
    assert app["object-src"] == ["'none'"]
    assert len(app) >= 10, f"only {len(app)} directives — is the reader finding the list?"
    # The hosts the Jul 2026 drift was about, as a regression tripwire.
    assert any("instagram.com" in h for h in app["frame-src"])
    assert any("tiktok.com" in h for h in app["frame-src"])
    assert any("player.vimeo.com" in h for h in app["frame-src"])


def test_the_policy_that_is_built_is_the_policy_that_is_sent():
    """Building it correctly and then sending something else is a live hole.

    This test reads the `csp` variable, so a mutation that assigns `""` to
    the header instead survives everything above — correct code, nothing
    sent. (It survived the first version of this file, which is why the
    check exists.) nginx overrides the app's header for every production
    route, so the population this protects is whoever runs against :8001 —
    exactly the people the drift detection is for.
    """
    tree = ast.parse(MAIN.read_text())
    sends = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        tgt = node.targets[0]
        if not (isinstance(tgt, ast.Subscript)
                and isinstance(tgt.slice, ast.Constant)
                and tgt.slice.value == "Content-Security-Policy"):
            continue
        sends.append(node.value)
    assert len(sends) == 1, (
        f"expected exactly one assignment to the Content-Security-Policy header, "
        f"found {len(sends)}"
    )
    assert isinstance(sends[0], ast.Name) and sends[0].id == "csp", (
        "the Content-Security-Policy header is set to "
        f"{ast.dump(sends[0])[:80]} rather than the `csp` built above it — so the "
        "policy this test compares is not the policy the app sends"
    )


@pytest.mark.skipif(
    not (VHOST_LIVE.exists() and os.access(VHOST_LIVE, os.R_OK)),
    reason="not the deployment host (or the vhost is unreadable) — "
           "the tracked-copy comparison above still runs",
)
def test_the_tracked_vhost_matches_the_live_one():
    """A tracked copy that has fallen behind the droplet is the same bug.

    Compared on the CSP alone rather than byte-for-byte: the tracked file
    carries an explanatory header the live one does not, and a diff of
    certificate paths or whitespace would make this fail for reasons nobody
    should have to triage.
    """
    live = _csp_from_vhost(VHOST_LIVE.read_text())
    tracked = _csp_from_vhost(VHOST_TRACKED.read_text())
    assert _directives(live) == _directives(tracked), (
        "scripts/nginx-gigsfill.conf has drifted from /etc/nginx/sites-available/"
        "gigsfill. Copy the live file over the tracked one (keeping its header)."
    )
