"""Every /api/ call the frontend makes must reach a route that serves that METHOD.

A button whose fetch 404s or 405s is the same dead control this tree has
shipped repeatedly -- the work does not land, nothing visibly changes, and the
person presses again. The difference from the other dead-button families is
that this one is checkable: FastAPI knows every path it serves, and the
frontend's URLs are string literals.

Two real finds on 2026-12-16, both of which had been unreachable-but-wrong for
months:

  * `approvePreferredArtist` in venue.create-gigs.js POSTed to
    /api/venues/{vid}/preferred-artists/{aid}/approve, removed 2026-10-05.
    Its own comment said that endpoint "was the one that was missed" -- true
    that morning, false by the afternoon.
  * `_submitReviewEdit` in artist-reviews.js PUT to /api/reviews/{review_id},
    which is DELETE-only, with an id its state never set. The mirror image of
    a Jul 2026 fix applied to the delete twin twenty lines below it and not to
    this one.

WHAT THIS CANNOT SEE, stated so nobody reads a green run as more than it is:
a URL assembled through a variable (`var u = base + '/x'; fetch(u)`), a method
passed as a variable, and anything built server-side. It reads literal URLs at
the call site only.
"""

import os
import re
import json
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(REPO, "app")

HELPER_METHOD = {
    "apiGetSafe": "GET", "apiGet": "GET",
    "apiPostSafe": "POST", "apiPost": "POST",
    "apiPutSafe": "PUT", "apiPut": "PUT",
    "apiDeleteSafe": "DELETE", "apiDelete": "DELETE",
}
OPENER = re.compile(r"\b(fetch|" + "|".join(sorted(HELPER_METHOD)) + r")\s*\(")


# ── the route table ───────────────────────────────────────────────────────────

def _route_table():
    """Import the app in a SUBPROCESS and read its routes.

    Importing backend.main here would pull the whole app -- schedulers, Stripe,
    Redis -- into the pytest process and into every later test in the session.
    """
    code = (
        "import json, os\n"
        "os.environ.pop('GIGSFILL_RUN_SCHEDULERS', None)\n"
        "from backend.main import app\n"
        "out=[]\n"
        "for r in app.routes:\n"
        "    p=getattr(r,'path',None); m=getattr(r,'methods',None)\n"
        "    if p: out.append([p, sorted(m) if m else []])\n"
        "print('@@@'+json.dumps(out))\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=REPO,
                         capture_output=True, text=True, timeout=300)
    if "@@@" not in res.stdout:
        pytest.fail("could not read the route table:\n" + res.stdout[-3000:]
                    + "\n" + res.stderr[-3000:])
    raw = json.loads(res.stdout.split("@@@", 1)[1].splitlines()[0])
    table = {}
    for path, methods in raw:
        table.setdefault(re.sub(r"\{[^}]*\}", "{}", path), set()).update(methods)
    return table


# ── reading the frontend ──────────────────────────────────────────────────────

def _strip_html_comments(src):
    # Blank the body but keep newlines, so reported line numbers stay true.
    return re.sub(r"<!--.*?-->",
                  lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)


def _strip_js_line_comments(src):
    """Drop whole comment LINES.

    Deliberately not the char-scanning stripper some suites here use: it reads
    a regex literal like /'/g as the start of a string and desynchronises
    everything after it. A URL inside a `//` comment is prose -- this repo's
    oldest sweep trap -- and dropping the line is enough for it.
    """
    out = []
    for line in src.split("\n"):
        s = line.lstrip()
        out.append("" if s.startswith(("//", "*", "/*")) else line)
    return "\n".join(out)


def _balanced_args(src, open_paren):
    depth = 0
    for j in range(open_paren, min(len(src), open_paren + 6000)):
        c = src[j]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return src[open_paren + 1:j]
    return None



def _consume_value(expr, j):
    """End index of one interpolated value starting at j, or None.

    Must balance brackets: `(parseInt(gigId, 10) || 0)` holds a COMMA, and a
    reader that stops at the first comma ends the whole URL there -- turning
    `'/api/gigs/' + (parseInt(gigId,10)||0) + '/unpublish'` into /api/gigs/*,
    a GET-only path, and reporting the POST as a mismatch. Four of the first
    twelve findings were this.
    """
    depth = 0
    k = j
    while k < len(expr):
        c = expr[k]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0:
            if c == "+" or c == "\n":
                break
            if c == ",":
                break
        k += 1
    return k if k > j else None


_LIT = re.compile(r"""(['"`])(/api/[^'"`\n]*)\1""")


def _url_pattern(expr):
    """Resolve the first /api/ literal in a call's arguments to a path pattern.

    Interpolated values become '*'. Concatenation is followed ACROSS NEWLINES:
    a URL in this tree is routinely two literals with the id between them on
    the next source line, and a matcher that stops at the newline truncates
    `'/api/gigs/' + id + '/unpublish'` to `/api/gigs/*` -- which then reads as
    a GET-only path and reports the POST as a mismatch. Five of the first six
    findings were that bug in the sweep, not in the code.
    """
    m = _LIT.search(expr)
    if not m:
        return None
    raw = m.group(2)
    i = m.end()
    while True:
        plus = re.match(r"\s*\+\s*", expr[i:], re.S)      # re.S: spans newlines
        if not plus:
            break
        j = i + plus.end()
        lit = re.match(r"""(['"`])([^'"`]*)\1""", expr[j:], re.S)
        if lit:
            raw += lit.group(2)
            i = j + lit.end()
            continue
        val = _consume_value(expr, j)
        if val is None:
            break
        raw += "*"
        i = val
    raw = raw.split("?")[0].split("#")[0]
    raw = re.sub(r"\$\{[^}]*\}", "*", raw)
    # A segment is left AS WRITTEN when an interpolated value is glued to a
    # name (`timezones*`, `*s`); _resolve offers both readings of it, because
    # the two are genuinely different URLs and only the routes can say which.
    segs = ["*" if (s and re.fullmatch(r"\d+", s)) else s
            for s in raw.split("/")]
    pat = re.sub(r"\*+", "*", "/".join(segs))
    if pat.endswith("/") and len(pat) > 5:
        pat = pat[:-1]
    return pat


def _method(fn_name, expr):
    if fn_name in HELPER_METHOD:
        return HELPER_METHOD[fn_name]
    lit = re.search(r"""method\s*:\s*['"]([A-Za-z]+)['"]""", expr)
    if lit:
        return lit.group(1).upper()
    if re.search(r"method\s*:\s*[A-Za-z_$][\w$]*", expr):
        return None          # computed method -- cannot tell, skip
    return "GET"


def _call_sites():
    sites = []
    for root, dirs, files in os.walk(APP):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for fn in sorted(files):
            if not fn.endswith((".js", ".html")):
                continue
            path = os.path.join(root, fn)
            src = open(path, encoding="utf-8", errors="replace").read()
            src = _strip_js_line_comments(_strip_html_comments(src))
            for m in OPENER.finditer(src):
                expr = _balanced_args(src, m.end() - 1)
                if expr is None:
                    continue
                pat = _url_pattern(expr)
                if not pat:
                    continue
                sites.append({
                    "file": os.path.relpath(path, REPO),
                    "line": src[:m.start()].count("\n") + 1,
                    "pattern": pat,
                    "method": _method(m.group(1), expr),
                })
    return sites


# ── matching ──────────────────────────────────────────────────────────────────

def _candidates(pattern, table, strict):
    """Routes a frontend pattern could reach.

    strict: a '*' (an interpolated value) aligns only with a route PARAMETER.
    loose:  it may also align with a literal segment. Loose is the fallback,
            because the frontend sometimes interpolates a constant -- but it is
            over-permissive: it once let /api/venues/*/preferred-artists match
            /api/venues/media/*, whose DELETE+PUT then explained away a GET.
    """
    ps = pattern.split("/")
    out = {}
    for route, methods in table.items():
        rs = route.split("/")
        if len(rs) != len(ps):
            continue
        ok = True
        for a, b in zip(rs, ps):
            if a == b:
                continue
            if b == "*" and (a == "{}" or not strict):
                continue
            if a == "{}" and (b == "*" or not strict):
                continue
            ok = False
            break
        if ok:
            out[route] = methods
    return out



def _forms(pattern):
    """Every reading of a pattern whose segments glue a name to a wildcard.

    `/api/demo-request/timezones*` is `'/api/demo-request/timezones' + qs` --
    a literal path plus a QUERY STRING -- but it could equally be a path
    continuation, and `/api/${kind}s/${id}` is a name fragment either side of
    an interpolation. Both readings are offered, drop-the-glue first, because
    a bare `*` matches only a route PARAMETER under strict matching and so
    cannot reach the literal route it most likely means. That is what reported
    PUT .../messages/read as unserved while the route plainly exists.
    """
    segs = pattern.split("/")
    choices = []
    for seg in segs:
        if seg and seg != "*" and "*" in seg:
            bare = seg.replace("*", "")
            opts = [bare] if bare else ["*"]
            if "*" not in opts:
                opts.append("*")
            choices.append(opts)
        else:
            choices.append([seg])
    out, seen = [], set()
    def walk(i, acc):
        if len(out) > 32:
            return
        if i == len(choices):
            f = re.sub(r"\*+", "*", "/".join(acc))
            if f and f not in seen:
                seen.add(f)
                out.append(f)
            return
        for o in choices[i]:
            walk(i + 1, acc + [o])
    walk(0, [])
    # also the whole-trailing-wildcard reading (a query string on the last segment)
    if pattern.endswith("*"):
        t = pattern.rstrip("*").rstrip("/")
        if t and t not in seen:
            out.append(t)
    return out


def _resolve(pattern, table):
    """(candidates, how) -- trying strict, then loose, then the trailing-* forms.

    A trailing '*' glued to a segment (`/api/admin/email-log*`) is ambiguous:
    it is usually an interpolated QUERY STRING, but it could be a path
    continuation. Both readings are tried before anything is reported.
    """
    forms = _forms(pattern)
    # STRICT on every form first. Trying loose on form #1 before strict on
    # form #2 is what let /api/venues/*/preferred-artists* resolve to
    # /api/venues/media/{} and report its own GET as a method mismatch.
    for strict in (True, False):
        for form in forms:
            got = _candidates(form, table, strict)
            if got:
                return got, ("strict" if strict else "loose")
    return {}, "none"


# ── the sweep ─────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def swept():
    table = _route_table()
    sites = _call_sites()
    return table, sites


def test_the_scan_found_the_frontends_api_calls(swept):
    """Presence half.

    Every other assertion in this file is an ABSENCE, which passes for free
    over an empty or mis-scoped scan. If the opener regex, the balanced-args
    reader or the comment stripper breaks, this is the test that says so.
    """
    table, sites = swept
    assert len(table) >= 500, f"route table looks truncated: {len(table)} paths"
    assert len(sites) >= 400, (
        f"only {len(sites)} frontend /api/ call sites found -- the scanner is "
        "probably broken, and every absence assertion here is now vacuous"
    )
    files = {s["file"] for s in sites}
    assert len(files) >= 40, f"only {len(files)} files contributed call sites"
    # the busiest surfaces must be in there
    for must in ("app/static/js/venue.create-gigs.js",
                 "app/static/js/gig-modal.js",
                 "app/static/js/artist.book-gigs.js"):
        assert must in files, f"{must} contributed no call sites"


def test_every_frontend_api_call_hits_a_real_path(swept):
    table, sites = swept
    missing = [s for s in sites if _resolve(s["pattern"], table)[1] == "none"]
    assert not missing, "frontend calls a path no route serves:\n" + "\n".join(
        f"  {s['file']}:{s['line']}  {s['method']} {s['pattern']}" for s in missing
    )


def test_every_frontend_api_call_uses_a_method_that_path_serves(swept):
    """A 405 is a dead button that looks like a server fault.

    `_submitReviewEdit` PUT to a DELETE-only path for months; the handler read
    `data.ok` off FastAPI's {"detail": "Method Not Allowed"} and alerted the
    person with those three words.
    """
    table, sites = swept
    bad = []
    for s in sites:
        if s["method"] is None:
            continue
        got, how = _resolve(s["pattern"], table)
        if not got:
            continue                      # reported by the path test
        allowed = set().union(*got.values())
        if s["method"] not in allowed:
            bad.append((s, sorted(allowed), how))
    assert not bad, "frontend uses a method the path does not serve:\n" + "\n".join(
        f"  {s['file']}:{s['line']}  {s['method']} {s['pattern']}  "
        f"-- serves {allowed} (matched {how})" for s, allowed, how in bad
    )


def test_the_removed_approve_endpoint_stays_removed(swept):
    """Tripwire for the one that came back as a 404 for ten weeks.

    The route was deleted 2026-10-05 for a stated reason -- it set
    status='approved' and notified nobody -- and the frontend caller outlived
    it. If either end reappears, the other is the thing to check.
    """
    table, sites = swept
    assert "/api/venues/{}/preferred-artists/{}/approve" not in table, (
        "POST /api/venues/{id}/preferred-artists/{id}/approve is back; it "
        "approves an artist without asking or telling them -- see the "
        "tombstones in backend/routes/venues.py and venue.create-gigs.js"
    )
    src = open(os.path.join(APP, "static/js/venue.create-gigs.js"),
               encoding="utf-8").read()
    body = _strip_js_line_comments(src)
    assert "approvePreferredArtist" not in body, (
        "approvePreferredArtist is back in live code (the tombstone comment is "
        "fine; a body is not)"
    )
