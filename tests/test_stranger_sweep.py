"""Wrapper for the HTTP sweeps. The work is in `tests/http/`.

Same pattern as the node harnesses: the sweep is a standalone script so it
can run in a subprocess against a database built from scratch, and so it can
be run by hand while chasing something. These tests make it part of the
suite.

Why a subprocess rather than a fixture: `backend/db.py` reads
`GIGSFILL_DB_PATH` once at import, and `conftest.py` has already imported it
by the time any test runs. A sweep that needs its own database — and this one
creates five accounts, a gig and a slot, then fires 127 mutating routes at
them — cannot get one in-process without reloading modules other tests hold
references into.
"""
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TIMEOUT = 900


def _run(script):
    env = dict(os.environ)
    # The script sets its own DB path; make sure conftest's does not leak in.
    env.pop("GIGSFILL_DB_PATH", None)
    env.pop("DATABASE_URL", None)
    return subprocess.run([sys.executable, str(ROOT / script)],
                           cwd=str(ROOT), capture_output=True, text=True,
                           timeout=TIMEOUT, env=env)


def test_no_mutating_route_lets_a_stranger_through():
    """tests/http/stranger_sweep.py — every mutating route that names an
    entity in its path, fired by somebody with no access to it.

    127 routes, nine of them outside the `/api` prefix. The sweep also
    guards itself against the four ways a security test can pass while
    testing nothing: an accidental admin, the email-verification lock, the
    CSRF layer, and a refusal nobody could have beaten anyway.
    """
    res = _run("tests/http/stranger_sweep.py")
    assert res.returncode == 0, res.stdout[-6000:] + res.stderr[-3000:]
    assert "FAIL" not in res.stdout, res.stdout[-6000:]
    # The headline numbers have to be in the output, so a sweep that silently
    # stopped enumerating cannot pass.
    assert "STRANGER GOT 2xx                   : 0" in res.stdout, res.stdout[-3000:]
    assert "refusals that were the harness     : 0" in res.stdout, res.stdout[-3000:]


def test_the_sweep_still_covers_the_whole_surface():
    """A sweep that stopped finding routes would report zero leaks forever.

    The count is asserted as a floor, not an exact number: routes get added.
    If this fails because the surface SHRANK, find out why before lowering
    it.
    """
    res = _run("tests/http/stranger_sweep.py")
    assert res.returncode == 0, res.stdout[-4000:]
    import re
    m = re.search(r"(\d+) mutating routes with an entity id", res.stdout)
    assert m, res.stdout[-2000:]
    found = int(m.group(1))
    assert found >= 120, f"only {found} routes enumerated"
    m2 = re.search(r"\((\d+) of them\s+outside /api\)", res.stdout)
    assert m2 and int(m2.group(1)) >= 9, (
        "the nine non-/api entity mutations must stay in scope: they are the "
        "ones the email-verification lock used to miss")


def test_the_verification_lock_covers_the_non_api_routes():
    """tests/http/verify_lock.py — an unverified account is refused on all
    nine session-authenticated entity mutations that live outside `/api`,
    reads stay open, the resend endpoint stays open, verifying unlocks the
    same writes, and the token flows stay out of scope.
    """
    res = _run("tests/http/verify_lock.py")
    assert res.returncode == 0, res.stdout[-6000:] + res.stderr[-3000:]
    assert "FAIL" not in res.stdout, res.stdout[-6000:]


def test_the_guarded_prefixes_still_cover_every_non_api_entity_route():
    """The middleware guards three prefixes. If a route is ever added
    outside `/api` that mutates an entity and does not start with one of
    them, it escapes the lock the way nine routes did until 2026-11-18.

    Static, because enumerating the app's routes is enough to answer it.
    """
    import ast
    import os
    import re
    import subprocess
    import sys
    import tempfile

    src = (ROOT / "backend/main.py").read_text()
    m = re.search(r"GUARDED_NON_API_PREFIX = \(([^)]*)\)", src)
    assert m, "the middleware no longer declares its non-/api prefixes"
    prefixes = tuple(ast.literal_eval(f"({m.group(1)})"))
    assert prefixes, prefixes

    # Ask the app itself, in a subprocess with its own database.
    code = (
        "import os, sys, tempfile; sys.path.insert(0, %r);"
        "os.environ['GIGSFILL_DB_PATH'] = os.path.join(tempfile.mkdtemp(), 'r.db');"
        "os.environ['GIGSFILL_SECRET_KEY'] = 'a'*64;"
        "import backend.main as m;"
        "print('\\n'.join(sorted({p for r in m.app.routes"
        " for p in [str(r.path)]"
        " if (getattr(r, 'methods', set()) or set()) &"
        " {'POST','PUT','DELETE','PATCH'} and not p.startswith('/api')})))"
        % str(ROOT)
    )
    env = dict(os.environ)
    env.pop("GIGSFILL_DB_PATH", None)
    env.pop("DATABASE_URL", None)
    out = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                         capture_output=True, text=True, timeout=300, env=env)
    assert out.returncode == 0, out.stderr[-2000:]
    paths = [p for p in out.stdout.splitlines() if p.startswith("/")]
    assert len(paths) >= 15, f"only found {len(paths)} non-/api mutating routes"

    # Token-authenticated public flows: the token is the credential and the
    # caller is usually not signed in, so the verify lock does not apply.
    escaped = [p for p in paths
               if not p.startswith(prefixes) and "{token}" not in p]
    assert not escaped, (
        "mutating routes outside /api that no guarded prefix covers, so an "
        f"unverified session can reach them: {escaped}")
