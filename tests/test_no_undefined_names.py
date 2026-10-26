"""No module may reference a name that does not exist.

Found 2026-10-26 while auditing the booking state machine. `book_slot`
referenced `gig_date_str` four times and never defined it, so **every slot
booking returned 500** — the core action of the product. It survived because
Python short-circuits `if not _freq_blast_waives and gig_date_str:`: the name
was only evaluated when there was no blast token, which is the ordinary path
an artist takes from the calendar, while the blast-link path used in testing
skipped it entirely.

Running pyflakes across the backend then found **17 more**, every one a
latent crash of the same kind:

  * `admin.py` had no module-level `logger` at all — the only `logger =` in
    the file sits inside a generated-code STRING. Three except-handlers
    raised NameError instead of logging and returning gracefully.
  * `main.py` called `logger` in the Sentry block ~420 lines before it is
    bound, at import time. Setting SENTRY_DSN would have crashed startup —
    while the comment beside it promised a no-code-change cutover.
  * `stripe_connect.py` used a bare `stripe` in the DISPUTE webhook, in a
    module that deliberately has no top-level import. The NameError was
    swallowed, leaving a chargeback unable to resolve its charge to a
    payment intent.
  * five `log_admin_action` and two `json` uses in `admin.py`, all inside
    try/except, so admin audit entries were silently dropped.

A unit test cannot catch these — they are names that do not exist on paths
nobody exercised. Static analysis is the only thing that finds them, so it
runs in the suite.
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pyflakes = pytest.importorskip("pyflakes", reason="pyflakes is the checker under test")


def test_no_undefined_names_anywhere_in_the_backend():
    proc = subprocess.run(
        [sys.executable, "-m", "pyflakes", str(ROOT / "backend")],
        capture_output=True, text=True,
    )
    bad = [l for l in proc.stdout.splitlines() if "undefined name" in l]
    assert not bad, (
        "these reference names that do not exist and will raise NameError "
        "when the line runs:\n  " + "\n  ".join(bad)
    )
