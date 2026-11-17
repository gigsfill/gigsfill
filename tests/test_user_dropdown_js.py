"""Drives tests/js/user_dropdown_dom.js. See that file's header."""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_header_menu_runs_against_a_real_dom():
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "user_dropdown_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_every_page_serves_the_same_version_of_the_menu():
    """The header is on ten pages. One left behind on an old cache-bust shows
    a different menu depending on where the person happens to be."""
    seen = {}
    for page in pathlib.Path(ROOT, "app").glob("*.html"):
        for m in re.finditer(r"user-dropdown\.js\?v=(\d+)", page.read_text()):
            seen.setdefault(int(m.group(1)), []).append(page.name)
    assert len(seen) == 1, seen
    assert next(iter(seen)) >= 31, seen
