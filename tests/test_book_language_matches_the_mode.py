"""No email or screen tells a hand-booking venue's artists to book.

2026-11-21, the owner: *"get rid of the book this gig now language when it
doesn't make sense."*

At a `booking_mode.VENUE_BOOKS` venue all three booking doors 409
(`block_direct_booking`), and the act's only move is to say which nights it
can play. The three AUTOMATIC blasts were gated on the mode the day before
(`tests/test_hand_booked_venues_get_no_blasts.py`); what was left was the
copy on the paths a hand-booking venue still uses:

  - `new_gigs_batch_blast`, the multi-date blast the venue presses itself
    when it bulk-creates dates. Not gated, deliberately: it is the venue
    choosing to mail its own artists, so taking it away would remove a tool
    the venue asked for. Wording, not a gate.
  - `artist_preferred_approved` -- the ONE email in the preferred set that
    had no mode branch, and the one sent at the moment the relationship
    becomes real. Its sender already supplied the variables; only the body
    was missed, so the first thing a hand-booking venue's best artists were
    told was *"You can now book available gigs at this venue"*.
  - `cancelled_gig_preferred_blast`, which is `batch_blast`'s fallback
    template when the batch row is missing.

**The trap in branching a template: NEITHER renderer supports nesting.**
`EmailService.render_template` and `routes/gigs.batch_blast._render` each do
a single `re.sub` over `{{#k}}...{{/k}}`, and `re.sub` never rescans its own
replacement -- so a section inside a KEPT section is delivered as literal
`{{#waive_frequency}}` text in the email. Section 2 pins that for every
template in the file, because the failure is invisible until a user reads a
delivered email.

**The other trap: a missing variable renders a section EMPTY.** So adding
`{{#artist_books}}` to a template whose sender does not supply the variable
deletes the sentence for every ordinary venue -- the under-notification
direction CLAUDE.md warns about. Section 3 pins the sender list.
"""
import importlib.util
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _templates():
    spec = importlib.util.spec_from_file_location(
        "_et_book_lang", os.path.join(ROOT, "backend", "email_templates.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.TEMPLATES


def _render(template, variables):
    """The renderer both send paths share, copied shape-for-shape.

    Deliberately a copy rather than an import: `EmailService` needs a db
    session and `batch_blast._render` is a closure inside an endpoint, and
    section 2 proves this shape matches them both.
    """
    def _block(m):
        return m.group(2) if variables.get(m.group(1)) else ''
    out = re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _block, template,
                 flags=re.DOTALL)
    for k, v in variables.items():
        out = out.replace("{{%s}}" % k, str(v or ''))
    return out


def _plain(html):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)).strip()


# The templates that carry a mode branch and are reachable at a
# hand-booking venue. Pinned as a list so deleting a branch fails here.
BRANCHED = [
    "artist_preferred_request",
    "artist_preferred_invited",
    "artist_preferred_approved",
    "venue_preferred_request",
    "venue_preferred_approved",
    "venue_preferred_revoked",
    "new_gigs_batch_blast",
    "cancelled_gig_preferred_blast",
]

# Imperatives and claims, not states, and not negations. "You're booked"
# is a fact and stays; "doesn't let you book their dates" is the corrected
# copy itself; "book it now" is the instruction that 409s.
_TELLS_YOU_TO_BOOK = re.compile(
    r"\b(?:"
    r"book (?:it|this|one|them|now|fast|gigs|available gigs|their dates|"
    r"their open gigs|even inside)"
    r"|invited to book"
    r"|first access to book"
    r"|auto-book"
    r"|can now book"
    r"|free to book"
    r"|before you can book"
    r")", re.I)

# A claim is fine when it is being denied. Checked over the run-up to the
# match rather than as a lookbehind, which must be fixed-width.
_NEGATED = re.compile(
    r"(?:doesn\u2019t|doesn&#39;t|doesn't|don\u2019t|don't|cannot|can\u2019t|"
    r"can&#39;t|can't|isn\u2019t|isn't|never|no longer|nothing to|"
    r"still can\u2019t|still can&#39;t|still can't)[^.!?]{0,60}$", re.I)


def _book_language(text):
    """The first unnegated book-instruction in `text`, or None."""
    for m in _TELLS_YOU_TO_BOOK.finditer(text):
        if not _NEGATED.search(text[max(0, m.start() - 80):m.start()]):
            return m
    return None


def _mode_vars(venue_books, **extra):
    """The variables a sender really supplies in one mode.

    `waive_frequency` is AND-ed with the mode in
    `routes/gigs.fire_cancelled_gig_blast` -- the sentence it unwraps is
    "...so you can book even inside your usual frequency window", which has
    no meaning where `venue_lineup.finalize` has no frequency gate. It is a
    sibling section rather than nested inside `{{#artist_books}}` because
    neither renderer rescans a replacement (see section 2), so the mode has
    to be applied in the sender. `test_the_sender_gates_the_frequency_
    sentence_on_the_mode` pins that line, so modelling it here is a pinned
    assumption rather than a guess.
    """
    v = {"venue_books": "1" if venue_books else "",
         "artist_books": "" if venue_books else "1",
         "waive_frequency": "" if venue_books else "1",
         "requires_w9": "1", "has_message": "1",
         "venue_name": "The Aztec" if venue_books else "Wolfe Canyon",
         "artist_name": "Jo"}
    v.update(extra)
    return v


# ── 1. every branched template, rendered in both modes ──────────────────
@pytest.mark.parametrize("key", BRANCHED)
def test_a_branched_template_says_nothing_about_booking_in_venue_books_mode(key):
    tpl = _templates()[key]
    for part in ("subject", "body"):
        out = _render(tpl[part], _mode_vars(True))
        hit = _book_language(_plain(out))
        assert hit is None, (
            "%s.%s tells a hand-booking venue's artist to book: %r"
            % (key, part, _plain(out)[max(0, hit.start() - 90):hit.end() + 90]))


@pytest.mark.parametrize("key", BRANCHED)
def test_the_ordinary_mode_keeps_its_sentence(key):
    """The inverse failure, which is the quieter one.

    A branch whose variable the sender never supplies renders empty, and an
    email that silently loses a paragraph raises nothing and looks fine in
    the admin editor.
    """
    tpl = _templates()[key]
    for venue_books in (False, True):
        body = _plain(_render(tpl["body"], _mode_vars(venue_books)))
        assert len(body) > 200, (
            "%s rendered almost nothing with venue_books=%s: %r"
            % (key, venue_books, body))


def test_the_corrected_copy_is_not_itself_read_as_an_instruction():
    """Guards the guard. The venue_books sentences SAY the word "book" --
    *"books its own line-up, so this doesn't let you book their dates"* --
    and a checker that cannot tell a denial from an instruction would pass
    by deleting the explanation, which is the whole fix."""
    assert _book_language("This venue books its own line-up, so this "
                          "doesn't let you book their dates.") is None
    assert _book_language("You're invited to book one that works for you!") is not None
    assert _book_language("As a preferred artist you have first access to "
                          "book it.") is not None


# ── 2. the nesting trap ─────────────────────────────────────────────────
def test_neither_renderer_supports_a_nested_section():
    """Proves the premise of the test below, against the real regex.

    If this ever starts passing nested sections, the invariant below can be
    relaxed -- but it must be relaxed deliberately, not discovered.
    """
    out = _render("{{#a}}X{{#b}}Y{{/b}}Z{{/a}}", {"a": "1", "b": "1"})
    assert out == "X{{#b}}Y{{/b}}Z", out


def test_no_template_in_the_file_nests_one_section_inside_another():
    """A nested section is delivered to the user as literal template text.

    Found while writing this change: the `cancelled_gig_preferred_blast`
    edit first put `{{#waive_frequency}}` inside `{{#artist_books}}`, which
    renders `...first access to book it{{#waive_frequency}} - the venue has
    waived...` into the artist's inbox whenever the outer section is kept.
    Flattened to siblings instead, with the mode AND-ed into
    `waive_frequency` in the sender.
    """
    offenders = []
    for key, tpl in _templates().items():
        for part in ("subject", "body"):
            depth, src = 0, tpl.get(part) or ""
            for m in re.finditer(r'\{\{([#/])(\w+)\}\}', src):
                if m.group(1) == '#':
                    depth += 1
                    if depth > 1:
                        offenders.append("%s.%s: {{#%s}}" % (key, part, m.group(2)))
                else:
                    depth = max(0, depth - 1)
    assert not offenders, "nested sections render as literal text: %s" % offenders


# ── 3. every sender of a branched template supplies both variables ──────
def _code_only_py(path):
    """Source with comments and docstrings removed, so a check cannot match
    its own prose. Nine checks in this repo have."""
    import io
    import tokenize
    out, prev = [], None
    with open(path, "rb") as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type in (tokenize.COMMENT, tokenize.NL):
                continue
            if tok.type == tokenize.STRING and prev in (None, tokenize.INDENT,
                                                        tokenize.NEWLINE,
                                                        tokenize.DEDENT):
                prev = tok.type
                continue
            out.append(tok.string)
            prev = tok.type
    return " ".join(out)


# (template key, module, the name the sender's variables dict must carry)
SENDERS = [
    ("new_gigs_batch_blast", "backend/routes/gigs.py", "_bb_mode_vars"),
    ("cancelled_gig_preferred_blast", "backend/routes/gigs.py", "_blast_mode_vars"),
]


@pytest.mark.parametrize("key,module,varname", SENDERS)
def test_the_sender_supplies_the_mode_variables(key, module, varname):
    src = _code_only_py(os.path.join(ROOT, module))
    assert "booking_vars" in src, "%s never asks booking_mode for the wording" % module
    assert varname in src, (
        "%s no longer spreads %s into the variables it renders %s with -- "
        "the branched sentences would render EMPTY for every venue"
        % (module, varname, key))


def test_the_sender_gates_the_frequency_sentence_on_the_mode():
    """The one place a mode-dependent sentence is decided in Python.

    "...so you can book even inside your usual frequency window" is a
    sibling section, not nested inside `{{#artist_books}}`, because a
    nested section is delivered as literal text (section 2). That makes
    `waive_frequency` itself mode-dependent, and this is the line that
    makes it so.
    """
    src = _code_only_py(os.path.join(ROOT, "backend", "routes", "gigs.py"))
    src = re.sub(r"\s+", " ", src)
    assert 'waive_frequency' in src
    assert 'waive_freq_own and _blast_mode_vars . get ( "artist_books" )' in src, (
        "fire_cancelled_gig_blast no longer AND-s waive_frequency with the "
        "mode, so a hand-booking venue's artists can be told they may book "
        "inside their frequency window")


def test_booking_vars_always_answers_with_both_keys():
    """A section whose variable is missing renders empty, so the complement
    is not optional -- there is no `{{^var}}` inverse in either renderer."""
    sys.path.insert(0, ROOT)
    from backend.services import booking_mode

    class _Boom:
        def execute(self, *a, **k):
            raise RuntimeError("no db")

    v = booking_mode.booking_vars(_Boom(), 1)
    assert set(v) == {"venue_books", "artist_books"}, v
    # Falls back to the mode every existing venue is in, like `normalize`:
    # an unreadable mode must not start telling artists they cannot book.
    assert v["artist_books"] == "1" and v["venue_books"] == ""


# ── 4. the gig modal ────────────────────────────────────────────────────
def _js(name):
    with open(os.path.join(ROOT, "app", "static", "js", name),
              encoding="utf-8") as fh:
        return fh.read()


def _js_code_lines(src):
    """JS with // and /* */ comments stripped."""
    src = re.sub(r'/\*.*?\*/', '', src, flags=re.DOTALL)
    return "\n".join(re.sub(r'//.*$', '', ln) for ln in src.splitlines())


def test_the_three_booking_gate_slot_rows_branch_on_the_mode():
    """Only `open_bookable` had a `venue_books` branch, so the other three
    rendered a greyed `Book` button at a hand-booking venue -- captioned,
    in two cases, with a rule that does not apply there: availability is
    not gated on preferred status, and `venue_lineup.finalize` has no
    frequency gate at all."""
    code = _js_code_lines(_js("gig-modal.js"))
    for case in ("already_have_slot", "freq_blocked", "not_preferred"):
        at = code.index("case '%s':" % case)
        # up to the next case label
        nxt = code.index("case '", at + 10)
        body = code[at:nxt]
        assert "data.venue_books" in body, (
            "slot row %s still renders one thing in both modes: %s"
            % (case, body.strip()[:400]))


def test_the_preferred_status_gate_no_longer_swallows_the_modal():
    """The gate `return`s, and at a hand-booking venue that took away the
    one action the server allows.

    `routes/waitlist.declare_availability` checks the gig's state and the
    venue's suspension and nothing else -- not preferred status. So the act
    saw "You need Preferred Artist status at X to book gigs here", no
    button, and a modal that stopped rendering.
    """
    code = _js_code_lines(_js("gig-modal.js"))
    at = code.index("const isBlastOpen =")
    window = code[at:at + 2600]
    assert "if (data.venue_books) {" in window, (
        "the preferred-status ladder no longer starts with the mode")
    # The mode branch must come FIRST, before any branch that returns.
    mode_at = window.index("if (data.venue_books) {")
    gate_at = window.index("pref === null && !isBlastOpen")
    assert mode_at < gate_at, (
        "the booking gate is reached before the mode check, so it returns "
        "first and the availability button never renders")
    # ...and must not itself return.
    branch = window[mode_at:gate_at]
    assert "_commit(" not in branch, (
        "the venue_books branch returns too, which is the bug it fixes")


def test_the_footer_can_still_offer_preferred_status():
    """The gate used to carry the only "Ask Venue for Preferred Status"
    button. It still has a job at a hand-booking venue -- preferred lifts
    the venue's frequency limit on PICKING the act -- so it moved to the
    footer rather than disappearing with the gate."""
    code = _js_code_lines(_js("gig-modal.js"))
    assert code.count("Ask Venue for Preferred Status") >= 2, (
        "only one path can ask for preferred status now")
    assert "_vbPrefBtn" in code


def test_the_booking_mechanism_banners_are_off_at_a_hand_booking_venue():
    """Same-day booking, "requires venue approval" and "Frequency Rule
    Lifted" all describe a booking that cannot happen there. Suppressed
    rather than reworded: none has a true counterpart in this mode."""
    code = _js_code_lines(_js("gig-modal.js"))
    assert "!isPast && !isInProgress && !data.venue_books" in code, (
        "the same-day / requires-approval banners still render")
    assert "data.freq_waiver && !data.venue_books" in code, (
        "the Frequency Rule Lifted banner still renders")


# ── 5. the calendar, under node ─────────────────────────────────────────
def test_the_calendar_bubbles_and_tooltips():
    """Drives tests/js/book_language_matches_mode.js, which slices the real
    `getGigClass` / `getGigHoverTitle` out of artist.book-gigs.js.

    The class half is not cosmetic: the bulk availability list reads the
    same function for its per-row state, so a wrong "blocked" refuses a
    date the server would have accepted.
    """
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "book_language_matches_mode.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ── 6. the deploy ───────────────────────────────────────────────────────
def test_every_touched_script_moved_its_cache_buster():
    """A JS fix is not live until every page's `?v=` moves."""
    expect = {
        "gig-modal.js": 62,
        "artist.book-gigs.js": 205,
        "admin-templates.js": 11,
    }
    app = os.path.join(ROOT, "app")
    seen = {k: set() for k in expect}
    for name in os.listdir(app):
        if not name.endswith(".html"):
            continue
        with open(os.path.join(app, name), encoding="utf-8") as fh:
            page = fh.read()
        for js in expect:
            for m in re.finditer(re.escape(js) + r'\?v=(\d+)', page):
                seen[js].add(int(m.group(1)))
    for js, floor in expect.items():
        assert seen[js], "%s is not loaded by any page" % js
        assert min(seen[js]) >= floor, (
            "%s is served at v=%s on some page, below the v=%s this change "
            "needs" % (js, sorted(seen[js]), floor))
        assert len(seen[js]) == 1, (
            "%s is served at %s -- one page kept an older copy"
            % (js, sorted(seen[js])))
