"""When a night RUNS: the span from the first slot's start to the last
slot's end.

2026-12-05, the owner, of the four summary panels above the venue
calendar: *"have Start and End time of all Slots like '7:00 PM -
11:00PM'"*.

Most feeds in this tree already send their slot rows and the browser
spells the span itself (`gf-lineup-row.js:timeSpan`, the one speller).
Two cannot: `venue_lineup.picks_for_venue` is one row per PICK, and
`/api/me/venue-hold-offers` is one row per held gig across every venue a
user manages -- neither hydrates slots, and adding an N+1 slot fetch to
either for the sake of a label would be the wrong trade. So the span is
resolved in their SQL and sent as two scalars the same formatter reads.

**THE LAST SLOT'S END, NOT `MAX(end_time)`.** `gig_slots.start_time` and
`end_time` are 'HH:MM' text and compare as text, so a closing set running
22:00 -> 01:00 has the SMALLEST end time on the night: `MAX(end_time)`
would report that evening as finishing at 10pm, which is both wrong and
plausible-looking. Ordering by start and taking the last row's end is the
only reading that survives a set crossing midnight. The browser helper
applies the same rule to the slot arrays it gets, and
`tests/test_a_nights_span_is_its_slots.py` pins the two against each
other.

A cancelled slot is neither the start nor the end of anything, so it is
excluded -- the same rule the Gig Line-Up card's slot strip and the Open
Gigs panel's `_whatIsMissing` already apply.

The gig's own `start_time` / `end_time` are the COALESCE fallback, for a
legacy single-slot gig with no `gig_slots` rows at all (CLAUDE.md: they
exist, creation writes slot rows only when the payload carries slots).
"""


def select_sql(alias: str = "g") -> str:
    """Two correlated scalars, `span_start` and `span_end`, for `alias`.

    Returned WITHOUT a trailing comma, so the caller places it like any
    other select item. There are no braces anywhere in the SQL comments
    below, deliberately: CLAUDE.md records an f-string query 500'ing
    twice on a brace inside a `--` comment, the second time in the
    comment explaining the first.
    """
    a = str(alias)
    if not a.replace("_", "").isalnum():
        # Never interpolated from a request; a typo'd alias is a bug, and
        # failing loudly here beats a malformed query at the call site.
        raise ValueError(f"gig_span.select_sql: bad alias {alias!r}")
    return f"""
                   COALESCE((SELECT sp1.start_time FROM gig_slots sp1
                              WHERE sp1.gig_id = {a}.id
                                AND COALESCE(sp1.status, '') != 'cancelled'
                              ORDER BY sp1.start_time ASC
                              LIMIT 1), {a}.start_time) AS span_start,
                   -- The end of the LAST set, found by start order. Not
                   -- MAX of the end times: see the module docstring --
                   -- a set crossing midnight has the smallest end time
                   -- on the night.
                   COALESCE((SELECT sp2.end_time FROM gig_slots sp2
                              WHERE sp2.gig_id = {a}.id
                                AND COALESCE(sp2.status, '') != 'cancelled'
                              ORDER BY sp2.start_time DESC
                              LIMIT 1), {a}.end_time) AS span_end"""
