"""An ES module import is its own cached request and carries no version.

2026-11-22. `app/static/js/api.js` is not loaded by any `<script src>` — it
is imported by `artist.book-gigs.js` and `notifications-all.js`. So the
project's standing rule, *"the cache-buster IS the deploy"*, had a hole in
it: bumping the importer's `?v=` does nothing for the imported file, and a
returning browser keeps serving the copy it already has. `_readError` was
edited in api.js on 2026-11-21 and was not live for anyone with a cached
copy.

The fix is `?v=` on the SPECIFIER. The number has to match in every
importer: two different values instantiate the module twice, which is
harmless for stateless helpers and would stop being harmless the moment one
holds state.

This file is a sweep, not a list, so a THIRD importer added later is
covered without anybody remembering to come back here.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"

# `import ... from "./thing.js"` / `import "./thing.js"` / dynamic import().
_IMPORT = re.compile(
    r"""(?:^|\n)\s*import\s+(?:[^'"]*?from\s*)?['"](\.{1,2}/[^'"]+?\.js)(\?v=\d+)?['"]"""
)
_DYNAMIC = re.compile(
    r"""import\s*\(\s*['"](\.{1,2}/[^'"]+?\.js)(\?v=\d+)?['"]\s*\)"""
)


def _imports():
    """[(importer, specifier, version-or-None)] across app/static/js."""
    out = []
    for f in sorted(JS.glob("*.js")):
        src = f.read_text()
        for rx in (_IMPORT, _DYNAMIC):
            for m in rx.finditer(src):
                out.append((f.name, m.group(1), m.group(2)))
    return out


def test_the_sweep_sees_the_imports_it_is_meant_to():
    """A sweep that found nothing would pass this file trivially."""
    found = _imports()
    assert found, "no relative ES imports found at all -- this file is stale"
    importers = {i for i, _, _ in found}
    assert "artist.book-gigs.js" in importers, sorted(importers)
    assert "notifications-all.js" in importers, sorted(importers)
    assert any(s.endswith("api.js") for _, s, _ in found), found


def test_every_relative_module_import_carries_a_version():
    """Otherwise an edit to the imported file is silently not deployed."""
    bare = [f"{i} imports {s}" for i, s, v in _imports() if not v]
    assert not bare, (
        "these imports have no ?v=, so a fix in the imported file will not "
        "reach a browser that already has it: " + "; ".join(bare))


def test_every_importer_of_one_module_agrees_on_the_version():
    """Two values instantiate the module twice. Harmless for stateless
    helpers; not harmless the moment one holds state, and by then the cause
    is two numbers in two files nobody is comparing."""
    seen = {}
    for importer, spec, ver in _imports():
        seen.setdefault(spec, {}).setdefault(ver, []).append(importer)
    split = {s: v for s, v in seen.items() if len(v) > 1}
    assert not split, (
        "one module imported at two different versions: "
        + "; ".join(f"{s}: " + ", ".join(f"{k or 'no version'} in {sorted(v)}"
                                        for k, v in versions.items())
                    for s, versions in split.items()))


def test_an_imported_module_is_not_also_loaded_as_a_script():
    """Both at once means two copies with two different cache keys, and the
    `<script>` one would shadow nothing while quietly going stale."""
    app = ROOT / "app"
    tagged = set()
    for page in sorted(app.glob("*.html")):
        for m in re.finditer(r'src="/app/static/js/([\w.\-]+\.js)', page.read_text()):
            tagged.add(m.group(1))
    imported = {Path(s).name for _, s, _ in _imports()}
    both = sorted(tagged & imported)
    assert not both, (
        "loaded as a module AND as a plain script: " + ", ".join(both))
