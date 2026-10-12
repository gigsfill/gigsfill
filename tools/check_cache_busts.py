#!/usr/bin/env python3
"""Did you bump the ?v= on the JS you just changed?

Static JS here is served `public, max-age=86400` and busted by a `?v=N`
in the HTML that loads it. Change the file without changing the number
and every returning browser keeps the old copy for a day — while a fresh
browser, which is what every headless test uses, gets the new one. The
feature works perfectly for you and is invisible to the person who asked
for it, and nothing anywhere reports an error.

That is exactly how the Remind Artists button went missing: the call site
was added to venue.create-gigs.js (252KB, `?v=272`) and the number was
left alone.

    python3 tools/check_cache_busts.py            # working tree vs HEAD
    python3 tools/check_cache_busts.py --commit   # HEAD vs HEAD~1

Exit 1 when a changed file's version did not move.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args],
                          capture_output=True, text=True).stdout


def _versions(blob_source):
    """{js basename: {versions seen}} across every HTML file."""
    out = {}
    for html in sorted((ROOT / "app").glob("*.html")):
        text = blob_source(html)
        for name, ver in re.findall(r'([\w.\-]+\.js)\?v=(\d+)', text or ""):
            out.setdefault(name, set()).add(ver)
    return out


def main(commit_mode=False):
    if commit_mode:
        changed = _git("diff", "--name-only", "HEAD~1", "HEAD").split()
        before = lambda p: _git("show", f"HEAD~1:{p.relative_to(ROOT)}")
        after = lambda p: _git("show", f"HEAD:{p.relative_to(ROOT)}")
    else:
        changed = (_git("diff", "--name-only").split()
                   + _git("diff", "--name-only", "--cached").split())
        before = lambda p: _git("show", f"HEAD:{p.relative_to(ROOT)}")
        after = lambda p: p.read_text(errors="replace")

    js_changed = sorted({Path(c).name for c in changed
                         if c.startswith("app/static/js/") and c.endswith(".js")})
    if not js_changed:
        print("no JS changed — nothing to check")
        return 0

    old, new = _versions(before), _versions(after)
    stale = []
    for name in js_changed:
        if name not in new:
            print(f"  {name}: not referenced with ?v= in any HTML — skipped")
            continue
        if old.get(name) == new.get(name):
            stale.append((name, sorted(new[name])))
        else:
            print(f"  {name}: {sorted(old.get(name, []))} -> {sorted(new[name])}  ok")

    for name, vers in stale:
        print(f"  {name}: CHANGED but still ?v={','.join(vers)} — "
              f"returning browsers will keep the old copy", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main("--commit" in sys.argv))
