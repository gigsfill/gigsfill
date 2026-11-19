#!/usr/bin/env python3
"""Put the gig-detail rows of every email template in one order.

2026-11-16. Removing the duplicate Lineup row from `cancelled_gig_radius_blast`
and `artist_gig_edited` left their Styles row stranded after `{{slots_html}}`,
and surveying the rest showed the ordering had drifted in several places --
most visibly the two `hold_offer_*` templates, which put Title/Address after
the Lineup and ran the amenity rows in a different sequence.

The canonical order is the one the templates already mostly agree on: the
amenity block appears as Notes/Capacity/Arrival/Bar Tab/Food Tab/Stage/Sound/
Engineer/Lighting in 9 templates, against 3 and 1 for the alternatives.

Only CONSECUTIVE runs of recognised detail rows are sorted, so a row this
script does not know -- `Gig Pay`, `Your Payout`, `Reason`, `Total Charged` --
anchors the rows around it and nothing is ever moved across it. The sort is
stable, so equally-ranked rows (Venue/Artist) keep the order they had.

Run with --check to report drift without writing (used by the test suite).
"""
import argparse
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# The canonical sequence. A label absent from here is deliberately unranked.
ORDER = [
    ("Venue", "Artist", "Artists tried"),
    ("Address",),
    ("Title", "Event"),
    ("Date", "Gig date"),
    ("Time",),
    ("Pay",),
    ("Type",),
    ("Lineup",),
    # 2026-11-19: above Styles, the order the owner asked for in the
    # editors ("move Repertoire above Styles").
    ("Repertoire",),
    ("Styles",),
    ("<<slots_html>>",),
    ("Notes",),
    ("Capacity",),
    ("Arrival",),
    ("Bar Tab",),
    ("Food Tab",),
    ("Stage",),
    ("Sound",),
    ("Engineer",),
    ("Lighting",),
]
RANK = {label: i for i, group in enumerate(ORDER) for label in group}
_SLOT_RANK = RANK["<<slots_html>>"]


class _Ranks(dict):
    """Any `<<row_emitter>>` ranks where the slot table ranks."""
    def __missing__(self, key):
        if isinstance(key, str) and key.startswith("<<"):
            return _SLOT_RANK
        raise KeyError(key)

    def __contains__(self, key):
        return dict.__contains__(self, key) or \
            (isinstance(key, str) and key.startswith("<<"))


RANK = _Ranks(RANK)

# A conditional block is ONE unit even when it holds several rows: the
# hold_* templates wrap a spacer row and the Notes row in a single
# {{#notes_to_artist}}, and moving the label row alone would strand the
# spacer and split the conditional.
COND = re.compile(r'\{\{#(\w+)\}\}((?:\s*<tr>.*?</tr>)+)\s*\{\{/\1\}\}', re.S)
ROW = re.compile(r'<tr>\s*<td[^>]*>([^<>{}]{1,28}?)</td>\s*<td[^>]*>.*?</td>\s*</tr>', re.S)
PLAIN_ROW = re.compile(r'<tr>.*?</tr>', re.S)
# A bare `{{var}}` alone on a line INSIDE a table emits rows -- slots_html,
# slots_table_rows, booked_slots_html, line_items. Detected by what precedes
# it rather than from a hardcoded list, because the list was already wrong
# once: `{{slots_table_rows}}` was unlisted, which broke the hold_* detail
# table into two runs and made the band pass skip it silently.
BARE = re.compile(r'^[ \t]*(\{\{(\w+)\}\})[ \t]*$', re.M)


def _in_table(body, at):
    head = body[:at].rstrip()
    # A conditional close sits between the last row and the emitter in the
    # hold_* templates: `</tr>{{/band_formats}}\n{{slots_table_rows}}`.
    head = re.sub(r'(\{\{/\w+\}\})+$', '', head).rstrip()
    return head.endswith('</tr>') or head.endswith('<tbody>') or \
        bool(re.search(r'<table[^>]*>$', head))


def _label(fragment):
    """The detail label a block is ordered by: the first labelled row in it."""
    m = ROW.search(fragment)
    return m.group(1).strip() if m else None


def _blocks(body):
    """Every orderable block as (start, end, label, source)."""
    out, taken = [], []
    for m in COND.finditer(body):
        label = _label(m.group(0))
        if label is None:
            continue
        out.append((m.start(), m.end(), label, m.group(0)))
        taken.append((m.start(), m.end()))
    def _inside(i):
        return any(a <= i < b for a, b in taken)
    for m in PLAIN_ROW.finditer(body):
        if _inside(m.start()):
            continue
        label = _label(m.group(0))
        if label is None:
            continue
        out.append((m.start(), m.end(), label, m.group(0)))
    for m in BARE.finditer(body):
        start = m.start(1)
        if _inside(start) or not _in_table(body, start):
            continue
        out.append((start, m.end(1), "<<%s>>" % m.group(2), m.group(1)))
    out.sort()
    return out


def normalize(body):
    """Reordered body, and the runs that moved, as [(before, after)]."""
    blocks = _blocks(body)
    moved = []
    # Group into runs of consecutive ranked blocks separated only by space.
    runs, cur = [], []
    for i, b in enumerate(blocks):
        ranked = b[2] in RANK
        joins = bool(cur) and not body[cur[-1][1]:b[0]].strip()
        if ranked and (not cur or joins):
            cur.append(b)
        else:
            if len(cur) > 1:
                runs.append(cur)
            cur = [b] if ranked else []
    if len(cur) > 1:
        runs.append(cur)

    # Rewrite from the end so earlier offsets stay valid.
    for run in reversed(runs):
        order = [b[2] for b in run]
        want = sorted(run, key=lambda b: RANK[b[2]])
        if [b[2] for b in want] == order:
            continue
        moved.append((order, [b[2] for b in want]))
        # Keep the separators exactly where they were: splice the sorted
        # sources back into the same slots.
        pieces, pos = [], run[0][0]
        for slot, b in zip(run, want):
            pieces.append(body[pos:slot[0]])
            pieces.append(b[3])
            pos = slot[1]
        head = body[:run[0][0]]
        tail = body[run[-1][1]:]
        body = head + "".join(pieces[1:]) + tail
    return body, list(reversed(moved))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    src_path = ROOT / "backend" / "email_templates.py"
    src = io.open(src_path, encoding="utf-8").read()
    from backend.email_templates import TEMPLATES

    drift, edits = {}, 0
    for key, tpl in sorted(TEMPLATES.items()):
        body = tpl["body"]
        new, moved = normalize(body)
        if new == body:
            continue
        drift[key] = moved
        assert sorted(_blocks(new), key=lambda b: b[3]) and \
            sorted(b[3] for b in _blocks(new)) == sorted(b[3] for b in _blocks(body)), \
            f"{key}: the set of rows changed, not just their order"
        assert re.findall(r'\{\{[^{}]*\}\}', new).sort() == \
            re.findall(r'\{\{[^{}]*\}\}', body).sort()
        if not args.check:
            assert src.count(body) == 1, f"{key}: body not uniquely locatable in source"
            src = src.replace(body, new)
            edits += 1

    for key, moved in drift.items():
        print(f"{key}:")
        for before, after in moved:
            print(f"    {before}")
            print(f" -> {after}")
    if args.check:
        print(f"\n{len(drift)} template(s) out of canonical order")
        return 1 if drift else 0
    if edits:
        io.open(src_path, "w", encoding="utf-8").write(src)
    print(f"\nrewrote {edits} template(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
