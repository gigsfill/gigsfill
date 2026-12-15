"""Every link to the artist calendar names the act.

2026-12-05, the owner, after accepting a line-up offer by email at a
venue that requires a contract on booking: *"clicking email, Accept,
takes me to page, says contract in play, need to sign in, click gig,
etc....I sign in to the site, but get No Artist Selected error, then
just back to sign in page."*

THE MECHANISM. `app/static/js/artist.book-gigs.js` reads the act off the
QUERY STRING as its third statement:

    const artistId = params.get("artist_id");
    if (!artistId) { alert("No artist selected"); return; }

That `return` aborts the whole module before anything paints, so a link
without `artist_id` is not a degraded page -- it is a dead end, and one
that reads to the user as a broken login. `_hold_redirect_to_contract_
landing`'s docstring claimed the page "derives it from the artist's
session + the calendar selector"; it does not and never has. The page
cannot guess, deliberately: one account owns several acts (CLAUDE.md,
`_artist_for_user`), so guessing would show one band another band's
calendar.

WHAT THIS PINS, and why it is a sweep. Six links were broken at once,
across five modules, and only one of them was reported -- the other five
were the same mistake in places nobody had clicked yet:

  * `gigs.py` the contract landing (reported),
  * `gigs.py` the series-hold redirect, which SELECTs `wl.artist_id`
    with the comment "so the redirect can target the right calendar"
    and then leaves it out of the URL,
  * `open_gig_digest.py` twice -- every date in the artist weekly
    digest,
  * `billing_mode.py` the billing-mode-change email,
  * `email_templates.py` the payout-pending footer.

So the test is a source sweep over the whole backend rather than a test
of the one handler, and it checks two things about every link:

  1. it carries `artist_id`;
  2. every parameter it does carry is one the page actually reads.

(2) is not pedantry: three of the six ALSO named the gig with `gig` or
`gig_id`, neither of which that page reads -- the parameter that opens a
date is `open_gig`. Those links would have landed on the bare calendar
even with the act fixed.

COMMENTS AND DOCSTRINGS ARE STRIPPED FIRST. This is the fourth time in
this repo that an assertion of the form `"x" not in source` has caught
PROSE instead of code (CLAUDE.md records the other three), and this file
is the most likely yet to do it: the fix above left comments in five
modules quoting the broken URLs on purpose, to say what they used to be.
A sweep that reads them reports the bug as still live, for ever.
"""
import ast
import io
import os
import re
import tokenize

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT, "backend")
PAGE_JS = os.path.join(ROOT, "app/static/js/artist.book-gigs.js")

TARGET = "artist-book-gigs.html"

# Parameters `app/artist-book-gigs.html` and its scripts really read.
# `test_the_page_reads_every_parameter_this_test_allows` holds this list
# against the source, so a renamed parameter fails here rather than
# silently widening what the sweep accepts.
READ_PARAMS = {
    "artist_id",      # artist.book-gigs.js -- the one without which nothing paints
    "open_gig",       # opens a date's modal
    "tab",            # the ?tab= deep-link convention (CLAUDE.md: never #hash)
    "avail_venue",    # artist-book-gigs-init.js, the digest's "mark available"
    "blast_token",    # lets a non-preferred act book a gig it was emailed
    "declined_gig",   # artist.book-gigs.js:3606
}

# Parameters passed on purpose that nothing reads. An entry here is a
# DECISION, not a gap -- the same shape as `NO_SIDE` in
# `test_every_notification_knows_its_side.py`.
INERT_PARAMS = {
    # routes/waitlist.py's "book" redirect. Harmless decoration beside
    # `artist_id` + `open_gig`, which are what make that link work; left
    # alone rather than removed in case a future in-app step wants it.
    "waitlist_token",
    # Stripe Connect's return/refresh URLs round-trip these back to the
    # Payments tab so it can tell a completed onboarding from a bail-out.
    "stripe_refresh",
    "stripe_return",
}


def _code_only(path: str) -> str:
    """Source with comments and docstrings removed.

    `ast` for docstrings, `tokenize` for `#` comments. A failure to parse
    returns the raw text rather than nothing, so a syntax error in a
    swept file shows up as a sweep failure instead of as a clean pass.
    """
    raw = open(path, encoding="utf-8").read()
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        return raw
    doc_spans = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = getattr(node, "body", None) or []
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            d = body[0]
            doc_spans.add((d.lineno, d.end_lineno))
    lines = raw.split("\n")
    drop = set()
    for a, b in doc_spans:
        drop.update(range(a, b + 1))
    kept = [("" if (i + 1) in drop else l) for i, l in enumerate(lines)]
    out = "\n".join(kept)
    try:
        res = []
        for tok in tokenize.generate_tokens(io.StringIO(out).readline):
            if tok.type == tokenize.COMMENT:
                continue
            res.append(tok)
        return tokenize.untokenize(res)
    except Exception:
        # `untokenize` is fussy; a line-wise strip is enough for the
        # assertions below, which only ever look for substrings.
        return "\n".join(
            re.sub(r"(?<!['\"])#.*$", "", l) for l in out.split("\n")
        )


def _strip_js(src: str) -> str:
    """JS with block and line comments removed.

    `switchTab`'s own comments quote `tabName === 'lineup'` while
    explaining that the branch below them is unreachable, so a scan that
    reads comments would accept a name the code no longer handles. The
    fourth-time trap again, in the other language.
    """
    src = re.sub(r"/\*[\s\S]*?\*/", "", src)
    return re.sub(r"^\s*//.*$", "", src, flags=re.M)


def _py_files():
    for base, _dirs, files in os.walk(BACKEND):
        if "__pycache__" in base:
            continue
        for f in sorted(files):
            if f.endswith(".py"):
                yield os.path.join(base, f)


# `'...html' f'?artist_id=...'` is ONE url written as two adjacent
# literals, and most of these are: the query lands on the next source
# line. Joining them before the scan is what makes a bare link visible --
# without it the extractor stops at the quote after `.html` and every
# bare link reads as a harmless base. Five mutations survived the first
# version of this file for exactly that reason.
#
# `\s+` and not `\s*`, so an empty HTML attribute (`=""`) inside a
# template body is not mistaken for a join. A comma between two literals
# is a list, not a concatenation, and does not match.
_JOIN = re.compile(r"""(['"])\s+(?:[fFrRbB]{0,2})?\1""")


def _joined(src: str) -> str:
    return _JOIN.sub("", src)


# A bare `artist-book-gigs.html` that is a BASE a caller stamps the act
# onto, rather than a link anyone follows. An entry is a decision, and
# `test_the_one_bare_base_really_is_stamped` holds it to its promise --
# delete the stamping line and this file fails.
BASES = {
    ("backend/routes/gigs.py", "booking_url"),
}


def _links():
    """Every artist-calendar URL built anywhere in the backend.

    Yields (relative path, the URL text). The URL is sliced from
    `artist-book-gigs.html` to the first character that cannot be part
    of one -- a quote, a space, `<`, or the f-string brace that closes an
    interpolation -- which keeps `{{artist_id}}` and `{int(aid)}` inside
    the span while stopping at the end of the literal.
    """
    for path in _py_files():
        src = _joined(_code_only(path))
        rel = os.path.relpath(path, ROOT)
        for m in re.finditer(re.escape(TARGET), src):
            tail = src[m.end():m.end() + 220]
            url = TARGET
            for ch in tail:
                if ch in "'\"` <>\n":
                    break
                url += ch
            line_start = src.rfind("\n", 0, m.start()) + 1
            yield rel, url, src[line_start:m.start()]


def _params(url: str):
    """Parameter names in a URL, `{{tmpl}}` and f-string braces survived."""
    q = url.split("?", 1)
    if len(q) == 1:
        return []
    query = q[1].split("#", 1)[0]
    names = []
    for part in re.split(r"&(?:amp;)?", query):
        if not part:
            continue
        names.append(part.split("=", 1)[0])
    return names


# ─────────────────────────────────────────────────────────────────────
# 1. the rule
# ─────────────────────────────────────────────────────────────────────

def _act_arrives_by_name(rel: str, url: str) -> bool:
    """Does the act reach this URL through an interpolated name?

    A link may be assembled rather than written out --
    `f"...html{aid_part}#hold_book={token}"`, where `aid_part` is
    `"?artist_id=..."` or `""`. Resolving the placeholder is what tells
    that apart from a link that really names no act; reading a WINDOW
    around the link instead would pass any link that merely sits near
    the word, which is most of them in `routes/gigs.py`.
    """
    src = _code_only(os.path.join(ROOT, rel))
    for name in re.findall(r"\{([A-Za-z_][A-Za-z_0-9]*)\}", url):
        for m in re.finditer(
                r"^\s*" + re.escape(name) + r"\s*=(?!=)(.*?)$",
                src, re.M):
            # `artist_id=`, WITH the equals sign: the assignment has to
            # build the query parameter, not merely mention the words.
            # Matching the bare name let `{token}` in the series-hold
            # redirect borrow an `artist_id` from a nearby line and pass
            # while naming no act at all.
            start = m.start(1)
            if "artist_id=" in src[start:start + 240]:
                return True
    return False


def test_every_calendar_link_carries_the_act():
    """A link with no `artist_id` ends at "No artist selected"."""
    bare = []
    for rel, url, prefix in _links():
        if "artist_id" in url:
            continue
        if _act_arrives_by_name(rel, url):
            continue
        # A BARE url is flagged like any other. It used to be waved
        # through as "probably a base", and that one line is what let
        # four bare dead-end links sit in the tree: three error pages'
        # only way back, and the payout email's View Calendar button.
        # The real bases are named in `BASES`, by variable.
        m = re.search(r"([A-Za-z_][A-Za-z_0-9]*)\s*=(?!=)[^=]*$", prefix)
        if m and (rel, m.group(1)) in BASES:
            continue
        bare.append(f"{rel}: {url or '(bare)'}")
    assert not bare, (
        "these build an artist-calendar link with no artist_id, so the "
        "page alerts 'No artist selected' and aborts before painting:\n  "
        + "\n  ".join(bare))


def test_no_calendar_link_names_a_parameter_the_page_ignores():
    """`?gig=` and `?gig_id=` are read by nothing; `open_gig` is the one."""
    unknown = []
    for rel, url, _prefix in _links():
        for name in _params(url):
            if name in READ_PARAMS or name in INERT_PARAMS:
                continue
            unknown.append(f"{rel}: ?{name}=  (in {url})")
    assert not unknown, (
        "the artist calendar reads only "
        + ", ".join(sorted(READ_PARAMS))
        + " -- these pass something else, which does nothing:\n  "
        + "\n  ".join(unknown))


def test_the_sweep_actually_finds_links():
    """A sweep that matches nothing passes every assertion above.

    `_code_only` is doing real work on five modules here; a bug in it
    that returned an empty string would make this file vacuous, which is
    the failure mode CLAUDE.md records as a green suite meaning untested.
    """
    found = list(_links())
    assert len(found) >= 20, f"only found {len(found)} links -- sweep broken"
    mods = {rel for rel, _u, _p in found}
    for expect in ("backend/routes/gigs.py",
                   "backend/services/open_gig_digest.py",
                   "backend/email_templates.py"):
        assert expect in mods, f"{expect} has calendar links and was not swept"


def test_the_page_reads_every_parameter_this_test_allows():
    """The allowlist is held against the page, not just asserted.

    `READ_PARAMS` is what makes the test above meaningful, so a parameter
    renamed in the JS must fail here rather than quietly let the sweep
    accept a name nothing reads any more.
    """
    js = open(PAGE_JS, encoding="utf-8").read()
    init = open(os.path.join(ROOT, "app/static/js/artist-book-gigs-init.js"),
                encoding="utf-8").read()
    both = js + "\n" + init
    missing = [p for p in sorted(READ_PARAMS) if f'"{p}"' not in both
               and f"'{p}'" not in both]
    assert not missing, (
        "READ_PARAMS names parameters the page does not mention: "
        + ", ".join(missing))


def test_no_link_deep_links_into_a_tab_that_does_not_exist():
    """`?tab=<name>` is the deep-link convention on both calendars, and
    `switchTab` bails on a name it cannot resolve -- silently, landing
    the reader on the default tab. The review-ask fallback pointed at
    `tab=reviews` on BOTH pages and neither has ever had one.
    """
    # A name is valid if it is a PANEL (`#<name>-tab` in the markup) or
    # an ALIAS `switchTab` translates for itself. `lineup` is the live
    # example of the second: the Gig Line-Up board stopped being a tab on
    # 2026-12-04 and the name was kept as an address, translated in one
    # place "because there is no list of who holds such a link".
    tabs = {}
    for page, init, key in (
            ("app/artist-book-gigs.html",
             "app/static/js/artist-book-gigs-init.js", "artist"),
            ("app/venue-create-gigs.html",
             "app/static/js/venue-create-gigs-init.js", "venue")):
        html = open(os.path.join(ROOT, page), encoding="utf-8").read()
        js = open(os.path.join(ROOT, init), encoding="utf-8").read()
        names = set(re.findall(r'id="([a-z-]+)-tab"', html))
        names |= set(re.findall(r"tabName\s*===\s*'([a-z-]+)'", _strip_js(js)))
        tabs[key] = names
    assert tabs["artist"] and tabs["venue"], "found no tabs -- scan broken"
    assert "lineup" in tabs["venue"], (
        "the `lineup` alias is no longer recognised by switchTab, so "
        "every link already sent that names it is a dead end")

    bad = []
    for path in _py_files():
        src = _joined(_code_only(path))
        rel = os.path.relpath(path, ROOT)
        for page, key in (("artist-book-gigs.html", "artist"),
                          ("venue-create-gigs.html", "venue")):
            for m in re.finditer(re.escape(page) + r"[^'\"<>\s]*", src):
                for t in re.findall(r"[?&](?:amp;)?tab=([a-z-]+)", m.group(0)):
                    if t not in tabs[key]:
                        bad.append(f"{rel}: ?tab={t} is not a tab on {page}")
    assert not bad, "\n  ".join([""] + bad)


# ─────────────────────────────────────────────────────────────────────
# 2. the reported link, behaviorally
# ─────────────────────────────────────────────────────────────────────

def test_the_contract_landing_link_carries_the_act_and_the_token():
    """The reported one, through the real builder.

    Order matters: the query must come BEFORE the fragment, or the act
    ends up inside the hash where `params.get` cannot see it. And the
    hash has to survive, because `hold-offers-banner.js` is what reads
    `#hold_book=` to auto-open the contract.
    """
    from backend.routes.gigs import _hold_redirect_to_contract_landing
    html = _hold_redirect_to_contract_landing(
        "TOK123", 780, 1139, "Aztec Brewing", "2026-12-20", artist_id=42)
    m = re.search(r'href="(/app/artist-book-gigs\.html[^"]*)"', html)
    assert m, "no calendar link in the contract landing page"
    link = m.group(1)
    assert "artist_id=42" in link, link
    assert "hold_book=TOK123" in link, link
    assert link.index("artist_id") < link.index("#"), (
        "the act is inside the fragment, where the page cannot read it: "
        + link)
    assert ":1139" in link, "the picked slot is no longer in the deep link"


def test_the_contract_landing_still_renders_without_an_act():
    """`artist_id` is optional in the signature, and absent means no
    query -- never a literal `artist_id=None`, which the page would read
    as a real act id and then 403."""
    from backend.routes.gigs import _hold_redirect_to_contract_landing
    html = _hold_redirect_to_contract_landing(
        "TOK123", 780, None, "Aztec Brewing", "2026-12-20")
    assert "artist_id" not in html, html[:400]
    assert "hold_book=TOK123" in html


def test_both_contract_landing_callers_pass_the_act():
    """The builder taking the argument is half of it; the two call sites
    in the accept path have to hand it over, and both had the act in a
    row they had already SELECTed."""
    src = _code_only(os.path.join(BACKEND, "routes/gigs.py"))
    calls = [m for m in re.finditer(r"_hold_redirect_to_contract_landing\(",
                                    src)]
    # one definition + two call sites
    assert len(calls) == 3, f"expected 3 mentions, found {len(calls)}"
    for m in calls[1:]:
        window = src[m.end():m.end() + 300]
        window = window[:window.index("))") + 2] if "))" in window else window
        assert "artist_id=" in window, (
            "a contract-landing caller does not pass the act:\n" + window)


def test_the_series_redirect_carries_the_act():
    """The sibling. It SELECTs `wl.artist_id` for exactly this and then
    dropped it, which is why the comment and the code disagreed.

    Asserted on the URL ITSELF, not on a window around it: the first
    version of this test read 400 characters before the link, which still
    contained the `_aid = int(row["artist_id"] or 0)` line, so removing
    the act from the URL passed. A window test near code that mentions
    the thing it is looking for cannot fail.
    """
    src = _joined(_code_only(os.path.join(BACKEND, "routes/gigs.py")))
    i = src.find("#series-hold=")
    assert i > 0, "the series-hold redirect is gone"
    url_start = src.rfind("artist-book-gigs.html", 0, i)
    assert url_start > 0, "the series-hold hash is no longer on a calendar url"
    url = src[url_start:i]
    assert ("artist_id" in url
            or _act_arrives_by_name("backend/routes/gigs.py", url)), (
        "the series-hold redirect names no act -- it resolves one two "
        "lines up and must put it in the URL:\n" + url)


def test_the_one_bare_base_really_is_stamped():
    """`BASES` is a promise, so it is held to it.

    `routes/gigs.py`'s multi-date blast builds a bare calendar URL and
    stamps the act onto it per recipient, a couple of hundred lines
    later. That is the only legitimate bare one in the tree; if the stamp
    goes, the exemption becomes a dead-end link that this file would
    otherwise keep waving through.
    """
    src = _code_only(os.path.join(BACKEND, "routes/gigs.py"))
    assert re.search(
        r"artist_booking_url\s*=\s*f?[\"']\{booking_url\}\?artist_id=", src), (
        "booking_url is exempt in BASES because a caller stamps the act "
        "onto it -- that caller is gone")


# ── The same rule, on the FRONTEND ────────────────────────────────────
#
# Everything above walks `backend/` and nothing else, so the browser's
# own links to this page were never swept -- and on 2026-12-15 two of
# them were bare: `contract-sign-init.js` sent an artist to
# `/app/artist-book-gigs.html` with no query after they signed their
# contract AND after they uploaded a signed PDF. The contract flow is
# the one an act cannot skip, so the dead page sat at the end of the
# most important path on the site.
#
# The tell that it was the same mistake, not a different one: the VENUE
# countersign redirect in that very file has always carried
# `?venue_id=`. Somebody knew the pattern and applied it to one of the
# three redirects -- exactly the shape of the eight server-built links
# found on 12-05, and of `contracts.py` patching one of four call sites
# of the sign-email guard.
#
# A sweep covers exactly the directory it walks.

JS_DIR = os.path.join(ROOT, "app/static/js")


def _js_files():
    for name in sorted(os.listdir(JS_DIR)):
        if name.endswith(".js"):
            yield os.path.join(JS_DIR, name)


def _statement_around(src, idx):
    """The smallest run of code the link is built in.

    Backwards to the nearest `;{}` and forwards to the next `;`. A fixed
    character window either truncates a template literal spanning three
    lines or reaches into the next statement and borrows its
    `artist_id`; this file already records both failures in its Python
    half.
    """
    start = max(src.rfind(c, 0, idx) for c in ";{}")
    end = src.find(";", idx)
    return src[start + 1 if start >= 0 else 0: end if end >= 0 else len(src)]


def test_every_frontend_link_to_the_artist_calendar_names_the_act():
    bad = []
    for path in _js_files():
        rel = os.path.relpath(path, ROOT)
        src = _strip_js(open(path, encoding="utf-8").read())
        for m in re.finditer(r"artist-book-gigs\.html", src):
            stmt = _statement_around(src, m.start())
            if "artist_id" not in stmt:
                bad.append(f"{rel}: {stmt.strip()[:120]}")
    assert not bad, (
        "a calendar URL built in the browser that does not name the act "
        "-- artist.book-gigs.js alerts 'No artist selected' and aborts "
        "the module, so the page is dead, not degraded:\n  "
        + "\n  ".join(bad))


def test_the_frontend_sweep_can_see_the_links_it_checks():
    """A presence half, because four absence assertions over an empty
    scan pass for free -- and `_strip_js` removing too much would do
    exactly that.
    """
    hits = 0
    for path in _js_files():
        src = _strip_js(open(path, encoding="utf-8").read())
        hits += len(re.findall(r"artist-book-gigs\.html", src))
    assert hits >= 5, (
        f"only {hits} calendar links found in app/static/js -- the "
        "comment stripper is eating code, so the sweep above is vacuous")


def test_the_contract_page_sends_each_side_to_its_own_calendar():
    """The specific regression, pinned by behaviour of the source.

    Both artist redirects and the venue one must name their entity, and
    an id that cannot be resolved must NOT produce a bare `?artist_id=`
    or `?venue_id=` -- a parameter present and empty is read by the page
    as absent, which is the dead end again with a longer URL.
    """
    src = _strip_js(open(os.path.join(JS_DIR, "contract-sign-init.js"),
                         encoding="utf-8").read())
    assert "'/app/artist-book-gigs.html'" not in src, (
        "a bare artist-calendar redirect is back in the contract flow")
    assert re.search(r"artist_id=['\"]\s*\+\s*encodeURIComponent", src), (
        "the artist redirect no longer names the act")
    assert re.search(r"venue_id=['\"]\s*\+\s*encodeURIComponent", src), (
        "the venue countersign redirect no longer names the venue")
    # The fallback: no id -> the site root, never a half-built query.
    assert "(contractData.venue_id || '')" not in src, (
        "`?venue_id=` with an empty value is a dead end, not a fallback")
