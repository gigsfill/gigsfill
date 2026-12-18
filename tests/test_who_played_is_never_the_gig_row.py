"""`gigs.artist_id` is NULL on a slot-booked gig, so it cannot answer "who played".

CLAUDE.md states the rule plainly — *"Never read `gigs.artist_id` (NULL on a
slot-booked gig) or a `venue_charge`'s `artist_id` (NULL on every such row) to
find out who played"* — and `services/gig_artists.py` exists to answer it. But
until 2026-12-18 nothing enforced it, and the tree holds **146** raw reads of
that column across 20+ files.

This is the half of known issue 21 (the single-slot/multi-slot split, ~2-3 days
of structural refactor) that can be had without the refactor. The refactor
would remove the branching; this removes the BUG CLASS the branching causes,
which is the part worth paying for.

The sweep is three-tier, because most of those 146 reads are perfectly correct:

  1. The QUERY itself considers both shapes — it names `gig_slots`, a
     `COALESCE(..., artist_id)`, a `UNION`, or filters on `is_multi_slot`.
  2. Failing that, the enclosing FUNCTION does — `delete_gig` is the pattern:
     its first query reads `g.artist_id` for the venue-side fields and a
     fallback name, then a second `SELECT DISTINCT gs.artist_id FROM gig_slots`
     recovers the acts to notify. Its own comment records the bug that taught
     it ("artist_user_id got an in-app notification and no email was sent").
  3. Failing both, the site must be named below with a reason.

146 reads narrow to 26 queries at tier 1 and **five sites** at tier 2, all of
them admin accounting views driven `FROM transactions t`, where the gig's
column is only a name fallback behind the transaction's own `artist_id`. Each
is exempted by (file, function) rather than by file — a file-level exemption
waves through every future query in that file, which is the mistake
`test_modal_backdrop.py` made until 2026-11-25.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"

RISKY = re.compile(r"\b(?:g|gigs)\.artist_id\b")
# The query already asks the question both ways.
QUERY_OK = re.compile(r"gig_slots|COALESCE\s*\(\s*\w*\.?artist_id|UNION|is_multi_slot", re.I)
# The function recovers the slot artists somewhere else (one call deep is not
# needed: every real instance in this tree does it in the same function).
FUNC_OK = re.compile(r"gig_slots|slots_on|gig_artists|is_multi_slot|booked_slots", re.I)

EXEMPT = {
    ("routes/admin.py", "get_accounting"):
        "driven FROM transactions t; a `venue_charge` parent's payout is summed "
        "from its child `artist_payout` rows by an explicit CASE (the May 2026 "
        "fix), and g.artist_id only backs a name",
    ("routes/admin_payments.py", "search_payments"):
        "an admin listing FROM transactions t — identity is t.artist_id, "
        "g.artist_id is the `a2` fallback behind COALESCE(a.name, a2.name)",
    ("routes/admin_payments.py", "reconcile"):
        "same shape: a reconciliation listing over transaction rows",
    ("routes/admin_payments.py", "_send_artist_reversal_email"):
        "returns early unless t.artist_id is set and fans out with "
        "get_all_entity_users on THAT id; g.artist_id only backs the name",
}


def _sql_strings(tree):
    """Every string constant that looks like SQL, with its line number.

    Read from the AST so comments and docstrings cannot register as code —
    this tree has now had three sweeps count their own prose.
    """
    for node in ast.walk(tree):
        txt = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            txt = node.value
        elif isinstance(node, ast.JoinedStr):
            txt = "".join(v.value for v in node.values
                          if isinstance(v, ast.Constant) and isinstance(v.value, str))
        if txt and ("SELECT" in txt.upper() or "JOIN" in txt.upper()):
            yield node.lineno, txt


def _enclosing(tree, lineno):
    best = None
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if n.lineno <= lineno <= (n.end_lineno or n.lineno):
                if best is None or n.lineno > best.lineno:
                    best = n
    return best


def _scan():
    total_reads = 0
    tier1 = 0
    flagged = []
    for p in sorted(BACKEND.rglob("*.py")):
        if "test" in p.name:
            continue
        src = p.read_text()
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        lines = src.split("\n")
        rel = str(p.relative_to(BACKEND))
        for lineno, sql in _sql_strings(tree):
            hits = len(RISKY.findall(sql))
            if not hits:
                continue
            total_reads += hits
            if QUERY_OK.search(sql):
                tier1 += 1
                continue
            fn = _enclosing(tree, lineno)
            if fn is not None:
                body = "\n".join(lines[fn.lineno - 1:(fn.end_lineno or fn.lineno)])
                if FUNC_OK.search(body):
                    continue
            flagged.append((rel, lineno, fn.name if fn else "<module>",
                            " ".join(sql.split())[:160]))
    return total_reads, tier1, flagged


def test_nothing_reads_the_gig_row_alone_to_find_who_played():
    _, _, flagged = _scan()
    unlisted = [f for f in flagged if (f[0], f[2]) not in EXEMPT]
    assert not unlisted, (
        "query reads gigs.artist_id and neither it nor its function considers "
        "gig_slots — on a slot-booked gig that column is NULL, so this answers "
        "'nobody':\n\n"
        + "\n\n".join(f"  {f}:{ln}  in {fn}()\n    {q}" for f, ln, fn, q in unlisted)
        + "\n\nEither resolve the act through services/gig_artists (slots_on / "
          "name_list / email_vars), recover the slot artists in the same "
          "function the way delete_gig does, or add (file, function) to EXEMPT "
          "with the reason it is safe."
    )


def test_the_sweep_can_still_see_the_tree():
    """Presence half: a reader that broke reports a clean tree.

    These floors are deliberately well under today's numbers — they exist to
    catch a sweep that has stopped finding anything, not to pin a count that
    every unrelated edit would move.
    """
    total_reads, tier1, _ = _scan()
    assert total_reads >= 80, (
        f"only {total_reads} reads of gigs.artist_id found in backend/ — there "
        "were ~146 on 2026-12-18. The reader is probably broken, and a broken "
        "reader reports every file clean."
    )
    assert tier1 >= 10, (
        f"only {tier1} queries resolved at tier 1 — the QUERY_OK pattern has "
        "probably stopped matching, which would push correct queries into the "
        "flagged list and train the next reader to exempt them"
    )


def test_every_exemption_still_names_a_real_site():
    """An exemption outliving its site reads as a decision nobody made."""
    _, _, flagged = _scan()
    live = {(f, fn) for f, _, fn, _ in flagged}
    stale = sorted(k for k in EXEMPT if k not in live)
    assert not stale, (
        f"EXEMPT names {stale}, which the sweep no longer flags — either the "
        "query was fixed (drop the entry) or the sweep stopped seeing it"
    )


def test_the_exemptions_are_per_site_not_per_file():
    """A file-level exemption waves through every future query in that file."""
    for key in EXEMPT:
        assert isinstance(key, tuple) and len(key) == 2, key
        assert key[1] and key[1] != "*", f"{key} is effectively file-wide"
        assert len(EXEMPT[key]) > 30, f"{key} has no real reason recorded"
