"""Which side's copy of a notification belongs on which page.

2026-11-21, the owner, on Venue Demo's Activity Center with ALL selected:

    *"i see this message when ALL button is highlighted...is wrong for
    sure...look into it: 'Booking Access Removed / You are no longer able
    to book gigs at 14 Cannons.'"*

That is the ARTIST's copy, written by `ban_artist`, and it was on the
venue's page. Each of these events writes two rows with the same
`notification_type`, so since 2026-11-20 every insert states its own side
in `entity_type`/`entity_id` and a stamped row never consults a heuristic.
Legacy rows have no stamp, and for those the message was the only tell --
the venue's copy addresses them in the second person.

The heuristic was `/^You\\s/`, and that is where this broke: the artist's
ban notification also opens with "You" ("You are no longer able to book
gigs at X"), as does their own request copy ("You requested preferred
status at X"). Matching the pronoun alone cannot tell the sides apart.

The three real venue-side sentences name an action the venue took --
"You approved X", "You denied X's preferred artist request", "You revoked
preferred status for X" -- so the test is the VERB. This file pins the
wordings against the senders, because the heuristic is only as good as its
agreement with them, and a fourth venue-side sentence added without a verb
here would silently land on the wrong page.

The seven legacy rows in production were also stamped by hand (all seven
artist-side), so the heuristic now covers only rows written by some future
path that forgets to stamp.
"""
import io
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS = ROOT / "app/static/js/activity-center.js"
SENDERS = ROOT / "backend/routes/preferred_artists.py"


def _heuristic():
    """The regex the page uses, lifted from the file so the test cannot
    drift from it."""
    src = JS.read_text()
    m = re.search(r"/\^You \(([a-z|]+)\)\\b/i", src)
    assert m, "the venue-copy heuristic is not where this test expects it"
    verbs = m.group(1).split("|")
    return re.compile(r"^You (" + "|".join(verbs) + r")\b", re.I), verbs


# ── the report ─────────────────────────────────────────────────────────
def test_the_artists_ban_notice_is_not_claimed_by_the_venue():
    """The exact sentence the owner saw on the wrong page."""
    rx, _ = _heuristic()
    assert not rx.match("You are no longer able to book gigs at 14 Cannons."), (
        "the artist's ban notice still reads as the venue's copy")


def test_the_artists_own_request_copy_is_not_claimed_either():
    """The near miss that `tests/test_preferred_request_js.py` caught the
    first time this heuristic was written."""
    rx, _ = _heuristic()
    assert not rx.match(
        "You requested preferred status at The Aztec Shawnee Theater.")


def test_the_venues_own_copies_are_still_recognised():
    rx, _ = _heuristic()
    for sentence in (
        "You approved Test Artist New as a preferred artist.",
        "You denied Fridays Past's preferred artist request.",
        "You revoked preferred status for Fifty Proof.",
    ):
        assert rx.match(sentence), sentence


# ── the heuristic has to agree with the senders ────────────────────────
# Every second-person sentence these senders write, and whose copy it is.
# Enumerated rather than inferred: which side a sentence belongs to is a
# fact about intent, and the source text cannot be read for it -- both
# sides are written in the same file, by the same function, often three
# lines apart. A new one added to `preferred_artists.py` fails
# `test_no_second_person_sentence_is_unclassified` below until it is
# listed here with a decision.
VENUE_COPIES = (
    "You approved {artist} as a preferred artist.",
    "You denied {artist}'s preferred artist request.",
    "You revoked preferred status for {artist}.",
)
ARTIST_COPIES = (
    "You are no longer able to book gigs at {venue}.",
    "You requested preferred status at {venue}.",
)


def test_the_heuristic_splits_the_two_sides_exactly():
    """The whole point, in one table. Both lists are real sentences from
    `preferred_artists.py`, and the reported bug was the first entry of
    ARTIST_COPIES landing in the venue's list."""
    rx, verbs = _heuristic()
    for sentence in VENUE_COPIES:
        text = sentence.format(artist="Test Artist New", venue="14 Cannons")
        assert rx.match(text), (
            f"a venue-side sentence the page no longer recognises: {text!r} "
            f"(it knows {verbs})")
    for sentence in ARTIST_COPIES:
        text = sentence.format(artist="Test Artist New", venue="14 Cannons")
        assert not rx.match(text), (
            f"an artist-side sentence claimed by the venue: {text!r}")


def test_no_second_person_sentence_is_unclassified():
    """A new "You ..." message in the senders has to be added to one of the
    two lists above, with a decision about whose page it belongs on. This
    is the test that makes that a decision rather than an accident."""
    src = SENDERS.read_text()
    known = {s.split("{")[0].strip().rstrip(".").lower()
             for s in VENUE_COPIES + ARTIST_COPIES}
    # Only a sentence that OPENS a string literal: the heuristic tests the
    # start of the message, and "...your status. You can now book..." is
    # mid-sentence, not an opener.
    for m in re.finditer(r'["\'](You [a-z]+)', src):
        opener = m.group(1).lower()
        assert any(k.startswith(opener) for k in known), (
            f"`preferred_artists.py` writes a second-person sentence this "
            f"file has never classified: {m.group(1)!r}. Add it to "
            f"VENUE_COPIES or ARTIST_COPIES.")


# ── a stamped row never asks ───────────────────────────────────────────
def test_a_stamped_row_bypasses_the_heuristic_entirely():
    """The heuristic is the fallback, not the rule. Anything written since
    2026-11-20 states its side, and the page must trust that over any
    reading of the text -- a venue's copy could be reworded tomorrow."""
    src = JS.read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("//"))
    assert "_stamped ? false :" in code, (
        "a row that states its own side must not reach the message test")
    assert re.search(r"_stamped\s*=\s*!!\(n\.entity_type && n\.entity_id\)",
                     code), "the stamp is (entity_type, entity_id)"


def test_the_senders_all_stamp_their_side():
    """Every row this file writes states its side, by whichever door it uses.

    It was eight raw inserts when this was written. Six of them became
    `notify_artist_team` / `notify_venue_team` / `create_notification`
    calls on 2026-11-30, which stamp the side themselves -- so counting
    inserts now measures the refactor rather than the rule, and a sweep
    that insists on eight would fail on the fix and pass on a ninth
    unstamped insert. Both doors are checked instead: a raw insert must
    name the columns, and a helper call must either be a team helper (it
    stamps) or pass `entity_type` explicitly.
    """
    src = SENDERS.read_text()
    inserts = re.findall(r"INSERT INTO notifications\s*\(([^)]*)\)", src)
    assert inserts, "preferred_artists.py writes no notifications at all"
    for cols in inserts:
        flat = " ".join(cols.split())
        assert "entity_type" in flat and "entity_id" in flat, (
            "an insert in preferred_artists.py does not state its side: "
            + flat[:120])

    # The helper door. `create_notification` takes the side as an
    # argument and defaults it to None, so an unstamped call is exactly
    # as invisible as an insert that omits the column was.
    code = _code_only(SENDERS)
    for m in re.finditer(r"create_notification\s*\(", code):
        call = _balanced(code, m.end() - 1)
        assert "entity_type" in call, (
            "a create_notification call in preferred_artists.py does not "
            "say whose side it is: " + call[:160])
    assert "notify_artist_team" in code and "notify_venue_team" in code, (
        "the team helpers are how both sides are reached here; if they are "
        "gone, the fan-out went back to one user per side")


def _code_only(path):
    """Source with `#` comments and docstrings stripped.

    This file's own comments quote the SQL and the argument names it
    searches for, which is the trap CLAUDE.md records as having bitten
    twice.
    """
    import ast
    import io as _io
    src = _io.open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    lines = src.splitlines()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            for ln in range(node.lineno - 1, node.end_lineno):
                lines[ln] = ""
    return "\n".join(l.split("#")[0] if l.count('"') % 2 == 0 else l
                      for l in lines)


def _balanced(src, open_paren):
    """The text of one call, from its `(` to the matching `)`."""
    depth, i = 0, open_paren
    while i < len(src):
        if src[i] == "(":
            depth += 1
        elif src[i] == ")":
            depth -= 1
            if depth == 0:
                return src[open_paren:i + 1]
        i += 1
    return src[open_paren:]
