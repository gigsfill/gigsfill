"""Stored timestamps must be converted from UTC before display.

Audited 2026-10-24. The droplet runs Etc/UTC and every timestamp is written
by `datetime('now')` or `utcnow()`, so every value in the database is UTC.
`new Date("2026-10-23 06:31:00")` parses that as LOCAL time, so a viewer in
California saw "Oct 23, 6:31 AM" for a row written at 11:31 PM on the 22nd —
seven hours out, and a whole DAY out for anything stored between 00:00 and
08:00 UTC, which is every Pacific evening.

24 call sites were parsing without a marker. Three of them were comparisons
rather than display: `offer_expires_at` in the venue calendar, where a
waitlist offer would have flipped to "expired" seven hours early.

`timezone-utils.js` already had `parseUTC`/`formatUTC` doing this correctly —
the fix was to use them, not to add a second helper beside them.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "app" / "static" / "js"
UTIL = JS_DIR / "timezone-utils.js"

# Fields that hold a stored UTC timestamp. A bare calendar date (a gig date)
# is deliberately NOT here: it must parse as LOCAL midnight or the day shifts.
TS_FIELD = re.compile(
    r"""new Date\(\s*([A-Za-z_$][\w$.\[\]'"]*"""
    r"""(?:_at|_login|_seen|created|sent_at|timestamp)[\w$.\[\]'"]*)\s*\)""",
    re.I,
)


def _unmarked_sites():
    bad = []
    for p in sorted(JS_DIR.glob("*.js")):
        for i, line in enumerate(p.read_text(errors="replace").split("\n"), 1):
            for m in TS_FIELD.finditer(line):
                seg = line[max(0, m.start() - 10): m.end() + 14]
                if "'Z'" in seg or '"Z"' in seg or "T00:00:00" in seg:
                    continue
                bad.append(f"{p.name}:{i}  {m.group(1)}")
    return bad


def test_no_timestamp_is_parsed_as_local_time():
    bad = _unmarked_sites()
    assert not bad, (
        "these read a stored UTC timestamp as local time — use parseUTC() / "
        "formatUTC() / _utcMs() from timezone-utils.js:\n  " + "\n  ".join(bad)
    )


def test_the_shared_helper_still_handles_every_stored_shape():
    """Real values include a space separator, an existing T, fractional
    seconds, and bare dates. parseUTC must cope with all four."""
    src = UTIL.read_text(encoding="utf-8")
    assert re.search(r"\^\\d\{4\}-\\d\{2\}-\\d\{2\}\$", src), \
        "parseUTC must special-case a bare date so the day cannot shift"
    assert "'T'" in src or '"T"' in src, "must normalise the space separator"
    assert "'Z'" in src or '"Z"' in src, "must mark the value as UTC"


def test_comparisons_have_a_helper_that_returns_a_number():
    """`new Date(stored) > new Date()` was the shape that made an offer expire
    seven hours early. _utcMs returns epoch ms, and NaN (not 0) on failure so
    a bad value compares false rather than claiming 1970."""
    src = UTIL.read_text(encoding="utf-8")
    assert "function _utcMs" in src
    assert "NaN" in src.split("function _utcMs")[1][:400], \
        "_utcMs must return NaN on an unparseable value, not 0"
