"""How many of you? — one list, and it ends where the server stops.

2026-11-22, the owner, about the reply form on the artist's public calendar:
*"instead of one to whatever do it like we did on the other page where it
has 123456789+ or however we did it"*.

The other page is `app/showcase.html`, which had the list inline. The form
on the profile had a different, hand-made one: five options stopping at
"5+ of us", whose "5+" carried the VALUE 6 — so a visitor bringing eight was
recorded as six, in the one number this whole feature exists to produce.

So the list lives in `app/static/js/gf-party-size.js` and both pages use it.
Its last value is not a style choice: `MAX_PARTY` in
`backend/routes/showcases.py` clamps every `party_size` on save, so an
option above it would be silently reduced and the visitor shown a number
the platform never stored.

This is the same rule the taxonomy lists follow (CLAUDE.md: the option
lists live in exactly two places and nowhere else), for the same reason —
and it is written as a sweep so a third copy pasted into a third page fails
here rather than drifting quietly.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "app" / "static" / "js" / "gf-party-size.js"
PAGES = {
    "showcase.html": ROOT / "app" / "showcase.html",
    "artist-profile.html": ROOT / "app" / "artist-profile.html",
}


def _sizes():
    """The list, read by RUNNING the module -- not by regexing it, so this
    cannot pass against a list the browser would never build."""
    out = subprocess.run(
        ["node", "-e",
         "process.stdout.write(JSON.stringify("
         "require('%s').sizes))" % SHARED],
        capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _max_party():
    src = (ROOT / "backend" / "routes" / "showcases.py").read_text()
    m = re.search(r"^MAX_PARTY\s*=\s*(\d+)", src, re.M)
    assert m, "MAX_PARTY is gone from routes/showcases.py"
    return int(m.group(1))


def test_the_list_stops_where_the_server_stops():
    """An option above MAX_PARTY is clamped on save, so the visitor would
    be shown a number that was never stored."""
    sizes = _sizes()
    assert sizes, "the shared list is empty"
    assert max(sizes) == _max_party(), (
        f"the list tops out at {max(sizes)} and the server clamps at "
        f"{_max_party()}")


def test_the_list_is_sane():
    sizes = _sizes()
    assert sizes[0] == 1, sizes
    assert sizes == sorted(set(sizes)), ("ascending and unique", sizes)
    # Every step of one at the bottom, where the difference is real: the
    # gap between one person and two is the gap between a head and a
    # couple, and an artist quoting a venue needs that.
    assert sizes[:8] == [1, 2, 3, 4, 5, 6, 7, 8], sizes


def test_the_last_option_is_marked_as_a_ceiling():
    """It is a cap, not a count -- somebody bringing thirty picks it, and
    "20" with no "+" tells them the platform thinks they said twenty."""
    out = subprocess.run(
        ["node", "-e",
         "process.stdout.write(require('%s').options())" % SHARED],
        capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    html = out.stdout
    top = max(_sizes())
    assert f">{top}+</option>" in html, html
    # And only the last one.
    assert html.count("+</option>") == 1, html


def test_a_value_between_options_picks_the_one_below_it():
    """A row already holding `party_size = 9` has no exact option. Showing
    "1" would invite the visitor to save a smaller number than the one
    they gave."""
    # The regex lives HERE, not inside a nested `node -e` string: escaping
    # a backslash through Python into a shell argument into JavaScript got
    # it wrong three layers deep and the test reported five nulls, which
    # reads as the function being broken rather than the test.
    out = subprocess.run(
        ["node", "-e",
         "const p=require('%s');"
         "process.stdout.write(JSON.stringify("
         "[9,20,30,0,null].map(n=>p.options(n))))" % SHARED],
        capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    picked = [(re.search(r'value="(\d+)" selected', h) or [None, None])[1]
              for h in json.loads(out.stdout)]
    assert picked == ["8", "20", "20", "1", "1"], picked


@pytest.mark.parametrize("page", sorted(PAGES))
def test_both_pages_load_the_party_list(page):
    html = PAGES[page].read_text()
    assert "gf-party-size.js" in html, (
        f"{page} renders the party picker without loading the shared list")
    # Before whatever uses it: a module loaded after its caller is a
    # fallback that silently ships.
    use = html.find("f-party")
    if use < 0:
        use = html.find("artist-profile-v2.js")
    assert html.index("gf-party-size.js") < use, (
        f"{page} loads the list after the code that calls it")


def test_no_page_keeps_its_own_copy_of_the_list():
    """The whole point. A pasted list is correct exactly until MAX_PARTY
    moves, and the symptom is a number the platform quietly shrinks."""
    sizes = _sizes()
    needle = re.compile(r"\[\s*1\s*,\s*2\s*,\s*3\s*,\s*4\s*,\s*5\s*,\s*6\s*,"
                        r"\s*7\s*,\s*8\s*,")
    offenders = []
    for d in (ROOT / "app", ROOT / "app" / "static" / "js"):
        for f in sorted(list(d.glob("*.html")) + list(d.glob("*.js"))):
            if f.resolve() == SHARED.resolve():
                continue
            if needle.search(f.read_text()):
                offenders.append(f.name)
    assert not offenders, (
        "these look like a second copy of the party-size list: "
        + ", ".join(offenders))
    # And the shared file really is the one that has it.
    assert needle.search(SHARED.read_text()), (
        "the shared list no longer spells out 1..8; re-read this test")
    assert len(sizes) >= 10, sizes
