"""The venue can always see who it revoked or banned.

2026-11-20, the owner:

    *"venue side, My Artists, we should add 'Preferred Status
    Revoked/Banned' and put these artists in this button. that way venue
    user can always easily see who they've revoked or banned."*

Two bubbles existed and each hid the artists it was named after:

  * **Revoked** rendered only `${stats.revoked > 0 ? ...}`, and the counter
    behind it counted a revoked artist only `if ((artist.gigs_count || 0) >
    0)`. So a venue that revoked an artist it had never booked got no
    bubble, and the artist appeared in no list on the page -- which is
    exactly the artist the question is about (Aztec revoked Fridays Past on
    2026-11-20 with no booking between them).
  * **Banned** rendered only `${stats.banned > 0 ? ...}`.

One bubble now, rendered unconditionally like Denied, because a bubble
reading 0 answers "who have I revoked?" and a missing bubble does not.

The behavior lives in `tests/js/revoked_banned_bubble_dom.js`, driven under
jsdom against the real file: the counter, the filter predicate and the
template are three separate places to get this wrong, and a string test on
any one of them passes while the page stays blank. What is here is the
runner plus the two invariants that a future edit could quietly break.
"""
import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS = ROOT / "app/static/js/my-artists.js"


def _code():
    """The file without its comments. Six times in this repo a test has
    matched the prose above the code instead of the code."""
    out, in_block = [], False
    for line in JS.read_text().split("\n"):
        t = line.strip()
        if in_block:
            if "*/" in t:
                in_block = False
            continue
        if t.startswith("/*"):
            in_block = "*/" not in t
            continue
        if t.startswith("//"):
            continue
        out.append(line)
    return "\n".join(out)


def test_the_bubble_and_its_list_run_against_the_real_file():
    """Drives tests/js/revoked_banned_bubble_dom.js."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "revoked_banned_bubble_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        pytest.skip("jsdom not installed (npm install jsdom)")
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-2000:]
    assert "FAIL" not in res.stdout, res.stdout
    # The two that matter most, named, so a thinned suite shows up here
    # rather than passing quietly.
    assert "a revoked artist with NO gigs is counted" in res.stdout
    assert "the bubble renders at zero" in res.stdout


def test_the_bubble_is_not_conditional_on_its_own_count():
    """The shape to refuse, not just today's instance. A bubble hidden at
    zero cannot answer the question it is named after -- and a venue only
    goes looking for this list *because* it is not sure who is on it."""
    code = _code()
    assert "Preferred Status Revoked/Banned" in code, (
        "the merged bubble's label is gone")
    for gone in ("${stats.revoked > 0 ?", "${stats.banned > 0 ?"):
        assert gone not in code, (
            f"{gone} is back: the Revoked/Banned bubble must render at zero")
    # And the count it shows covers both.
    assert "stats.revokedOrBanned" in code


def test_a_revoked_artist_is_counted_whether_or_not_they_ever_played():
    """The gate that caused it: `if ((artist.gigs_count || 0) > 0)` around
    the revoked counter. `gigs_count` is a perfectly good condition for the
    Non-Preferred bubble, whose whole subject is gig history -- it is the
    wrong one here, where the subject is a decision the venue made."""
    code = _code()
    revoked_lines = [l for l in code.split("\n")
                     if "stats.revoked++" in l]
    assert len(revoked_lines) == 1, revoked_lines
    assert "gigs_count" not in revoked_lines[0], (
        "a revoked artist with no booking at this venue would be hidden "
        "again: " + revoked_lines[0].strip())


def test_a_banned_artist_is_never_counted_or_listed_as_preferred():
    """`ban_artist` hard-DELETEs the preferred_artists row, so a banned
    artist normally arrives as the synthetic `preferred_status: 'banned'`
    row the endpoint appends. A row carrying both would otherwise be filed
    under its old status. Counter and filter must apply the same rule --
    they did not, and the Preferred bubble read 1 while listing 2."""
    code = _code()
    # The counter tests the ban first -- ahead of the `approved` branch,
    # which is the one it would otherwise fall into.
    chain = code[code.index("calculateStats()"):code.index("return stats;")]
    banned = [l for l in chain.split("\n") if "stats.banned++" in l]
    pref = [l for l in chain.split("\n") if "stats.preferred++" in l]
    assert len(banned) == 1 and len(pref) == 1, (banned, pref)
    assert "is_banned" in banned[0], (
        "the ban must be recognised by its flag, not only by the status "
        "string: " + banned[0].strip())
    assert chain.index(banned[0]) < chain.index(pref[0]), (
        "the ban must be tested BEFORE the approved branch, or a banned "
        "artist is counted as Preferred")
    # The filter gives a banned row to the Revoked/Banned filter only.
    flt = code[code.index("filterArtists()"):]
    flt = flt[:flt.index("\n  }")]
    assert "const _banned" in flt and "is_banned" in flt, (
        "filterArtists must recognise a banned row")
