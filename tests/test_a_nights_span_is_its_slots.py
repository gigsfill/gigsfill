"""A night's hours are the first slot's start to the LAST slot's end.

2026-12-05, the owner, of the four summary panels above the venue
calendar: *"have Start and End time of all Slots like '7:00 PM -
11:00PM'"*.

WHY THIS FILE EXISTS. The span is resolved in two places, and it has to
be: most feeds send their slot rows and `gf-lineup-row.js:timeSpan`
spells the label in the browser, while `venue_lineup.picks_for_venue`
(one row per PICK) and `/api/me/venue-hold-offers` (one row per held gig
across every venue a user manages) hydrate no slots, so
`services/gig_span.py` resolves it in their SQL. Two resolvers for one
question is the shape CLAUDE.md records drifting three times over the
composed-HTML key sets, so they are pinned against each other here.

THE RULE THAT IS EASY TO GET WRONG. `gig_slots.start_time` and
`end_time` are 'HH:MM' text and compare as TEXT, so a closing set running
22:00 -> 01:00 has the SMALLEST end time on the night: `MAX(end_time)`
reports that evening as finishing at 10pm, which is wrong and entirely
plausible-looking. Ordering by start and taking the last row's end is the
only reading that survives a set crossing midnight, and both resolvers
have to apply it.

WHAT THIS DOES NOT CHECK: how any of it is laid out. There is no browser
here. `tests/test_the_two_banners_line_up.py` pins the column the label
goes in.
"""

import json
import pathlib
import re
import shutil
import sqlite3
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROW_JS = ROOT / "app" / "static" / "js" / "gf-lineup-row.js"

#: Every case is run through BOTH resolvers and the two answers compared.
#: `want` is the browser's formatted label; the SQL side answers the two
#: raw times that label is built from.
CASES = [
    # (name, gig start/end, slots as (number, start, end, status), want)
    ("one slot", ("19:00", "23:00"),
     [(1, "19:00", "23:00", "open")], "7:00 PM – 11:00 PM"),
    ("two sets span both", ("19:00", "21:00"),
     [(1, "19:00", "21:00", "open"), (2, "21:00", "23:00", "booked")],
     "7:00 PM – 11:00 PM"),
    # THE MIDNIGHT CASE. A max of the end times answers 21:00 here.
    ("a set crossing midnight", ("19:00", "21:00"),
     [(1, "19:00", "21:00", "open"), (2, "21:30", "01:00", "booked")],
     "7:00 PM – 1:00 AM"),
    # A cancelled slot is neither the start nor the end of anything.
    ("a cancelled last set", ("19:00", "21:00"),
     [(1, "19:00", "21:00", "open"), (2, "21:00", "23:00", "cancelled")],
     "7:00 PM – 9:00 PM"),
    ("a cancelled first set", ("19:00", "21:00"),
     [(1, "17:00", "18:00", "cancelled"), (2, "19:00", "22:00", "open")],
     "7:00 PM – 10:00 PM"),
    # The legacy single-slot gig, with no `gig_slots` rows at all.
    ("no slot rows", ("20:00", "23:30"), [], "8:00 PM – 11:30 PM"),
    # An absent end prints the start alone rather than a dangling dash.
    ("no end at all", ("20:00", None), [], "8:00 PM"),
]


# ── the SQL side ──────────────────────────────────────────────────────

def _sql_span(tmp_path, gig_times, slots):
    """`gig_span.select_sql` against a real sqlite db, as the feeds run it."""
    from backend.services.gig_span import select_sql

    db = sqlite3.connect(str(tmp_path / "span.db"))
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE gigs (id INTEGER PRIMARY KEY, "
               "start_time TEXT, end_time TEXT)")
    db.execute("CREATE TABLE gig_slots (id INTEGER PRIMARY KEY, gig_id INT, "
               "slot_number INT, start_time TEXT, end_time TEXT, status TEXT)")
    db.execute("INSERT INTO gigs (id, start_time, end_time) VALUES (1, ?, ?)",
               gig_times)
    for n, st, et, status in slots:
        db.execute("INSERT INTO gig_slots (gig_id, slot_number, start_time, "
                   "end_time, status) VALUES (1, ?, ?, ?, ?)",
                   (n, st, et, status))
    db.commit()
    row = db.execute(
        "SELECT g.id,\n%s\n FROM gigs g WHERE g.id = 1" % select_sql("g")
    ).fetchone()
    db.close()
    return row["span_start"], row["span_end"]


# ── the browser side ──────────────────────────────────────────────────

def _js_span(cases):
    """`gfLineupRow.timeSpan` on each case, from real slot arrays AND from
    the two `span_*` scalars, in one node run."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    payload = json.dumps(cases)
    script = """
      global.window = {};
      require(%s);
      const R = window.gfLineupRow;
      const out = JSON.parse(process.argv[1]).map(function (c) {
        return [R.timeSpan(c.fromSlots), R.timeSpan(c.fromScalars)];
      });
      process.stdout.write(JSON.stringify(out));
    """ % json.dumps(str(ROW_JS))
    res = subprocess.run(["node", "-e", script, payload],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


@pytest.fixture(scope="module")
def answers(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("span")
    cases, meta = [], []
    for i, (name, gig_times, slots, want) in enumerate(CASES):
        d = tmp / str(i)
        d.mkdir()
        span_start, span_end = _sql_span(d, gig_times, slots)
        cases.append({
            # The shape the slot-carrying feeds send.
            "fromSlots": {
                "start_time": gig_times[0], "end_time": gig_times[1],
                "slots": [{"slot_number": n, "start_time": st,
                           "end_time": et, "status": s}
                          for n, st, et, s in slots],
            },
            # The shape `picks_for_venue` and the hold banner send: no
            # slots, two scalars resolved in SQL.
            "fromScalars": {"span_start": span_start, "span_end": span_end},
        })
        meta.append((name, want, span_start, span_end))
    return list(zip(meta, _js_span(cases)))


@pytest.mark.parametrize("i", range(len(CASES)))
def test_the_two_resolvers_agree(answers, i):
    """The slot array and the SQL scalars produce the SAME label.

    This is the whole point: a panel reading slots and a panel reading
    `span_*` must not print one night two ways, and a venue sees both
    lists on one page.
    """
    (name, want, span_start, span_end), (from_slots, from_scalars) = answers[i]
    assert from_slots == want, (
        "%s: the slot array spells it %r, not %r" % (name, from_slots, want))
    assert from_scalars == want, (
        "%s: SQL resolved (%r, %r), which spells %r rather than %r -- the "
        "two resolvers disagree about one night"
        % (name, span_start, span_end, from_scalars, want))


def test_neither_resolver_takes_a_max_of_the_end_times():
    """The midnight rule, as source shape.

    The behavioural case above is the real guard; this fails on the
    tempting one-liner even if somebody writes a fixture whose sets all
    finish before midnight. `MAX(end_time)` and a `Math.max` over the
    ends are both wrong for the same reason.
    """
    src = (ROOT / "backend" / "services" / "gig_span.py").read_text(
        encoding="utf-8")
    # THE DOCSTRINGS QUOTE THE RULE, so they have to go before any source
    # search -- CLAUDE.md records that trap biting twice on `date('now')`.
    # Stripped via `ast`, not by blanking triple-quoted strings: the SQL
    # itself is a triple-quoted f-string RETURN value, and a regex that
    # removed it would leave an empty body in which every assertion about
    # the query passes or fails for the wrong reason (this file's first
    # draft did exactly that).
    import ast
    tree = ast.parse(src)
    body = src
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef,
                             ast.AsyncFunctionDef, ast.ClassDef)):
            if ast.get_docstring(node, clean=False) is None:
                continue
            lit = node.body[0].value
            seg = ast.get_source_segment(src, lit)
            if seg:
                body = body.replace(seg, "", 1)
    body = re.sub(r"--[^\n]*", "", body)
    assert not re.search(r"MAX\s*\(\s*\w*\.?end_time", body, re.I), (
        "gig_span takes a MAX of the end times; a set running 22:00 -> "
        "01:00 has the smallest end time on the night, so that reports "
        "the evening as finishing at 10pm")
    assert "ORDER BY sp2.start_time DESC" in body, (
        "gig_span no longer finds the last set by start order, which is "
        "the only reading that survives a set crossing midnight")


def test_the_feeds_that_cannot_send_slots_do_send_the_span():
    """Both halves land together, or the fix is inert.

    CLAUDE.md's recurring shape: a resolver nothing calls, or a column
    selected and never forwarded. `picks_for_venue` had exactly the
    second fault before this change -- the Ready To Finalize row read
    `g.end_time` and the query never selected it, so every row printed a
    bare start time and nothing failed.
    """
    vl = (ROOT / "backend" / "services" / "venue_lineup.py").read_text(
        encoding="utf-8")
    assert "_span_sql()" in vl, (
        "picks_for_venue no longer resolves the span, so the Ready To "
        "Finalize rows have no end time to print")
    route = (ROOT / "backend" / "routes" / "venue_lineup.py").read_text(
        encoding="utf-8")
    for key in ('"span_start"', '"span_end"'):
        assert key in route, (
            "the picks payload drops %s, so the panel reads it as absent "
            "and falls back to the gig's own first-set end" % key)
    gigs = (ROOT / "backend" / "routes" / "gigs.py").read_text(
        encoding="utf-8")
    assert "_span_sql('g')" in gigs and '"span_start": r["span_start"]' in gigs, (
        "the Pending Offers feed no longer carries the span, so the one "
        "list a venue reads about dates in flight is the only one of the "
        "four that does not say when they run")
