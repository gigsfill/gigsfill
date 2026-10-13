"""Guards against the drift that bit three times on 2026-10-12/13.

Each failure had the same shape: a reader of the fee settings that never
migrated when the model changed underneath it.

  * `/api/pricing` re-derived the two sides from `platform_fee_percent` plus
    the legacy `platform_fee_split`, and reported 2.5%/2.5% on a platform
    configured 5%/0% — telling artists they pay a fee they do not pay.
  * `get_stripe_keys()` SELECTed both per-side percentages and then dropped
    them from the dict it returned, so `resolve_percents()` fell through to
    the same legacy path.
  * The pay-increase path kept a hand-rolled 50/50 split below a total that
    had already been corrected, so raising a gig's pay would have deducted
    half the fee from an artist who pays nothing.

These tests fail loudly the next time someone adds a reader that computes
fees itself instead of asking `backend.services.platform_fees`.
"""
import ast
import pathlib
import re

ROOT = pathlib.Path("/opt/gigsfill/backend")

# Files allowed to contain the primitive arithmetic: the service that defines
# it, and db.py's one-time backfill of the legacy split into the new keys.
ARITHMETIC_ALLOWED = {"services/platform_fees.py", "db.py"}

HAND_ROLLED_TOTAL = re.compile(
    r"max\(\s*int\([^)]*fee_pct[^)]*\)\s*,\s*\w*min_fee\w*\s*\)", re.I)


def _py_files():
    return [p for p in ROOT.rglob("*.py") if "__pycache__" not in str(p)]


def test_no_hand_rolled_fee_totals():
    """A total must come from platform_fees, so the cap cannot be forgotten."""
    offenders = []
    for p in _py_files():
        rel = str(p.relative_to(ROOT))
        if rel in ARITHMETIC_ALLOWED:
            continue
        if HAND_ROLLED_TOTAL.search(p.read_text()):
            offenders.append(rel)
    assert not offenders, (
        "these compute a fee total themselves instead of calling "
        f"platform_fees.apply_bounds(): {offenders}")


def test_every_min_fee_reader_also_reads_the_cap():
    """A SELECT that fetches the floor but not the ceiling applies only half
    the bounds, which is how a capped platform over-charges on one path."""
    offenders = []
    for p in _py_files():
        rel = str(p.relative_to(ROOT))
        if rel == "db.py":          # seeds and migrations name keys individually
            continue
        for line in p.read_text().splitlines():
            if "platform_min_fee" in line and "SELECT" in line.upper():
                if "platform_max_fee" not in line:
                    offenders.append(f"{rel}: {line.strip()[:90]}")
    assert not offenders, "settings query reads the floor but not the cap:\n" + "\n".join(offenders)


def test_no_legacy_split_mode_branching_outside_the_service():
    """`platform_fee_split` is legacy. Branching on it re-derives the sides
    from a total and silently ignores an asymmetric configuration."""
    allowed = {"services/platform_fees.py", "db.py"}
    offenders = []
    for p in _py_files():
        rel = str(p.relative_to(ROOT))
        if rel in allowed:
            continue
        src = p.read_text()
        if re.search(r"==\s*[\"']artist_only[\"']|==\s*[\"']venue_only[\"']", src):
            offenders.append(rel)
    assert not offenders, (
        "these branch on the legacy split mode instead of calling "
        f"platform_fees.resolve_percents(): {offenders}")


def test_the_service_is_the_only_place_that_splits_a_total():
    """Every split must go through split_total, so `absorbs_artist_fee` and
    the per-side percentages are honoured identically everywhere."""
    offenders = []
    for p in _py_files():
        rel = str(p.relative_to(ROOT))
        if rel in ARITHMETIC_ALLOWED:
            continue
        for m in re.finditer(r"(\w*fee\w*)\s*=\s*\w*total\w*\s*//\s*2", p.read_text(), re.I):
            offenders.append(f"{rel}: {m.group(0)}")
    assert not offenders, "hand-rolled 50/50 split:\n" + "\n".join(offenders)
