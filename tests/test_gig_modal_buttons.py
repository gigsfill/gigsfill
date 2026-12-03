"""The shared gig modal's buttons are one set of two sizes.

2026-11-21, the owner, about "Mark as Un-Available This Date" sitting next to
Close: *"make them the same as Close button, the height and spacing around
edge of text...make sure all buttons on new features are the same."*

Two separate causes, and the second is the one that would have kept coming
back:

1. **Every button sized itself.** `._gig-btn` sets `font: 600 0.82rem/1` and
   `padding: 9px 18px`, and Close used it bare -- while fourteen other
   buttons each carried their own inline `font-size`/`padding`, in six
   different combinations (3px 9px, 3px 10px, 4px 10px, 4px 12px, 4px 14px,
   5px 12px). Any one of them next to Close looked wrong, and a new button
   had no size to copy except whichever neighbour it was pasted from.

2. **The CSS was on one page and the script on two.** The `._gig-btn*` rules
   lived in a `<style>` block inside artist-book-gigs.html; `gig-modal.js` is
   loaded by artist-book-gigs.html AND venue-create-gigs.html. So on the
   venue calendar every one of those classes resolved to nothing -- most
   visibly the Pick / Unpick buttons on the availability roster, which is a
   venue-only feature, rendered as raw browser-default buttons. The inline
   sizes were the only thing holding them together there, which is also why
   removing them had to come with moving the CSS.

No allowlist here on purpose. One was tempting -- the contract
download/upload/sign cluster was the oldest and least related -- but a dated
list of exceptions is how six sizes happened in the first place.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
JS = APP / "static" / "js"
CSS = APP / "static" / "css" / "gig-modal.css"

# Files that render `_gig-btn` markup for the shared modal.
BUTTON_SOURCES = ["gig-modal.js", "artist-availability-bulk.js"]


def _tags_with_class(src: str, needle: str):
    """Every opening tag in the source that carries `needle` in a class."""
    out = []
    for m in re.finditer(r"<(?:button|a|label)\b[^>]*?>", src, re.S):
        tag = m.group(0)
        if needle in tag:
            out.append((src[:m.start()].count("\n") + 1, tag))
    return out


def test_no_gig_button_sets_its_own_size():
    """`_gig-btn` and `_gig-btn-sm` are the only two sizes.

    Non-sizing inline style is still fine -- `cursor`, `display` and
    `margin` are what an <a> or <label> wearing a button class needs.
    """
    offenders = []
    for name in BUTTON_SOURCES:
        src = (JS / name).read_text()
        for line, tag in _tags_with_class(src, "_gig-btn"):
            style = re.search(r'style="([^"]*)"', tag)
            if not style:
                continue
            bad = [d for d in style.group(1).split(";")
                   if re.match(r"\s*(font-size|font|padding|padding-\w+)\s*:", d)]
            if bad:
                offenders.append("%s:%d  %s" % (name, line, ";".join(bad).strip()))
    assert not offenders, (
        "these size themselves instead of taking ._gig-btn / ._gig-btn-sm, "
        "so they do not match the Close button:\n  " + "\n  ".join(offenders))


# Hand-rolled buttons left in gig-modal.js, by line-anchor text. 2026-11-21:
# this was TWELVE, and my own sweep could not see them because it only looked
# at tags that already CARRIED a `_gig-btn` class -- so I reported the two I
# had spotted by eye as "the last inconsistent pair". These three are the
# hold-offer banner's own CTAs: a bespoke `#7c6bff` "Pick Your Dates →" and
# the accept/decline pair, which belong to the hold feature's visual language
# rather than this modal's. The list may SHRINK. If it grows, the new button
# is one nobody chose a tier for.
HAND_ROLLED_OK = []


def test_no_new_hand_rolled_button_appears_in_the_modal():
    """The sweep the earlier one should have been. Any `<button>` that sets
    its own padding or font-size WITHOUT a `_gig-btn` class is a button that
    chose its own size -- which is how six of them happened."""
    src = (JS / "gig-modal.js").read_text()
    offenders = []
    for m in re.finditer(r"<button\b(?:[^>]|\n)*?>", src):
        tag = m.group(0)
        if "_gig-btn" in tag:
            continue
        style = re.search(r'style="([^"]*)"', tag)
        if not style or not re.search(r"(padding|font-size)\s*:", style.group(1)):
            continue
        if any(ok in tag for ok in HAND_ROLLED_OK):
            continue
        offenders.append("line %d: %s"
                         % (src[:m.start()].count("\n") + 1,
                            re.sub(r"\s+", " ", tag)[:90]))
    assert not offenders, (
        "these size themselves with no tier at all:\n  " + "\n  ".join(offenders))


def test_the_allowlist_only_shrinks():
    """Each entry must still match something. A stale entry is permission
    nobody needs, and it hides the next real one."""
    src = (JS / "gig-modal.js").read_text()
    stale = [ok for ok in HAND_ROLLED_OK if ok not in src]
    assert not stale, ("allowlist entries that match nothing any more -- "
                       "delete them: %s" % stale)
    assert len(HAND_ROLLED_OK) == 0, (
        "the hand-rolled list grew to %d. It was 12 on 2026-11-21, then 3, "
        "then empty -- every button in this modal takes a named tier now, so "
        "a new entry here means somebody chose a size instead of a tier"
        % len(HAND_ROLLED_OK))


def test_the_three_sizes_are_defined_once_each():
    css = CSS.read_text()
    for sel in ("._gig-btn {", "._gig-btn-sm {", "._gig-btn-xs {",
                "._gig-btn-blue {", "._gig-btn-amber {", "._gig-btn-violet {"):
        assert css.count(sel) == 1, "%s defined %d times" % (sel, css.count(sel))
    for prop in ("font:", "padding:"):
        assert prop in css.split("._gig-btn {", 1)[1].split("}", 1)[0], (
            "._gig-btn no longer sets %s, so nothing sets the shared size" % prop)


def test_nothing_else_defines_the_button_classes():
    """One definition. The inline copy in artist-book-gigs.html is what made
    the venue page's buttons unstyled for two days without anyone noticing."""
    dupes = []
    for p in list(APP.glob("*.html")) + list((APP / "static" / "css").glob("*.css")):
        if p == CSS:
            continue
        if re.search(r"\._gig-btn(?:-\w+)?\s*(?:,|\{)", p.read_text()):
            dupes.append(p.name)
    assert not dupes, ("a second copy of the ._gig-btn rules appeared in %s -- "
                       "they belong only in gig-modal.css" % dupes)


def test_every_page_that_loads_the_modal_loads_its_stylesheet():
    """The failure this is really for: the script without the CSS renders
    browser-default buttons, which looks like a styling bug on a feature
    rather than a missing file."""
    missing = []
    for p in sorted(APP.glob("*.html")):
        page = p.read_text()
        if "gig-modal.js" not in page:
            continue
        if "gig-modal.css" not in page:
            missing.append(p.name)
    assert not missing, (
        "these load gig-modal.js with no gig-modal.css, so every _gig-btn "
        "on them falls back to browser defaults: %s" % missing)
    # And the inverse, so the link is not left behind on a page that stopped
    # using the modal.
    stray = [p.name for p in sorted(APP.glob("*.html"))
             if "gig-modal.css" in p.read_text()
             and "gig-modal.js" not in p.read_text()]
    assert not stray, "gig-modal.css is linked where the script is not: %s" % stray


def test_the_footer_buttons_match_close_exactly():
    """Close is `class="_gig-btn _gig-btn-ghost"` and nothing else. The four
    buttons that sit in the row WITH it must be the same shape -- a colour
    variant is fine, a size is not.

    Found by walking real tags and reading the text that FOLLOWS each one,
    not by searching for the label: every one of these labels is also quoted
    in a comment above the code that renders it, and the first draft of this
    test located the comment, walked back to the nearest unrelated `<button`
    and reported a contract button as the offender. Nine checks in this repo
    have matched their own prose; this was the tenth, for about a minute.
    """
    src = (JS / "gig-modal.js").read_text()
    labelled = []
    for m in re.finditer(r"<button\b[^>]*?>", src, re.S):
        tag = m.group(0)
        after = src[m.end():m.end() + 160]
        labelled.append((src[:m.start()].count("\n") + 1, tag, after))

    # "Mark as Un-Available" was here and is RETIRED, not forgotten.
    # 2026-12-02, the owner, counting the footer on a booked night: *"the
    # Gig Details modal has 5 butons across bottom and the 'Mark as
    # Un-Available' button doesn't fit... Un-Available and 'Can't Play'
    # are the same thing."* So the footer shows only the answer not yet
    # given, and the withdraw button is gone. "Can't Play" takes its place
    # in this list -- the contract it enforces (shares Close's sizing, no
    # inline font-size or padding) is unchanged.
    wanted = ["Show All Dates", "Ask Venue for Preferred Status",
              "Can\u2019t Play", "I'm Available"]
    problems = []
    for label in wanted:
        hits = [(ln, tag) for ln, tag, after in labelled if label in after]
        if not hits:
            problems.append("%r is not rendered by any button" % label)
            continue
        for ln, tag in hits:
            if "_gig-btn" not in tag:
                problems.append("%r (line %d) is not a _gig-btn" % (label, ln))
            style = re.search(r'style="([^"]*)"', tag)
            if style and re.search(r"(font-size|padding)\s*:", style.group(1)):
                problems.append("%r (line %d) sizes itself: %s"
                                % (label, ln, style.group(1)))
    assert not problems, problems


def test_this_check_does_not_read_its_own_comments():
    """Guarding the guard. The labels above appear in prose in the same
    file, so the finder must only ever see rendered markup."""
    src = (JS / "gig-modal.js").read_text()
    assert src.count("Mark as Un-Available") > 1, (
        "the comment quoting this label is gone, so this guard no longer "
        "guards anything -- re-point it at a label that is still quoted")
    tags = [m.group(0) for m in re.finditer(r"<button\b[^>]*?>", src, re.S)]
    assert not any("the owner" in t or "2026-" in t for t in tags), (
        "the tag finder is picking up comment text")


def test_the_decline_button_label_carries_no_qualifier():
    """THE SUCCESSOR to the withdraw button's label check.

    2026-11-21 the owner asked for *"Mark as Un-Available"*; on 2026-12-02
    he collapsed the two controls -- *"Un-Available and 'Can't Play' are
    the same thing"* -- so the withdraw button is retired and this is the
    one control for "no". An owner decision reversing an owner decision,
    repointed rather than worked around.

    The OFFER keeps its `multi` suffix -- "I'm Available This Date" says
    the answer covers every set on a multi-slot night, which is the one
    thing a reader could otherwise get wrong. A decline has nothing to
    qualify: there is one answer per (gig, artist) and it covers the night.
    """
    src = (JS / "gig-modal.js").read_text()
    at = src.find('id="gmCantPlayDateBtn"')
    assert at != -1, "the decline button is gone"
    label = src[src.index(">", src.index("onclick", at)) + 1:]
    label = label[:label.index("</button>")].strip()
    assert label == "Can\u2019t Play", repr(label)

    # And the offer still says it, so this is not a blanket removal.
    assert "I'm Available${multi ? ' This Date' : ''}" in src, (
        "the offer lost its multi-slot qualifier too -- that one was not "
        "asked for and is the label that needs it")


def test_the_decline_button_paints_no_colour_of_its_own():
    """Same contract the withdraw button carried before it was retired: a
    `_gig-btn` modifier, never a hand-rolled inline colour two shades off
    the class that already exists.

    Ghost rather than danger, deliberately: it is not a destructive
    action, it is the other half of an answer, and on an unanswered night
    it sits beside the primary "I'm Available" as the quieter of two
    equals."""
    src = (JS / "gig-modal.js").read_text()
    at = src.find('id="gmCantPlayDateBtn"')
    assert at != -1, "the decline button is gone"
    tag = src[src.rfind("<button", 0, at):src.index(">", at) + 1]
    assert "_gig-btn" in tag, tag
    assert "rgba(239,68,68" not in tag and "#ef4444" not in tag, (
        "painting its own red instead of using a class: %s" % tag)


def test_the_footer_never_offers_three_availability_controls():
    """2026-12-02: *"keeps the gigs modal less cluttered"*. The footer
    already carries Show All Dates, Ask for Preferred Status and Close, so
    a third availability button was the one that pushed it past the width.

    Read off `_availabilityBtn`'s RETURNS rather than counted in a
    rendered footer: the two answered states return one button each and
    the blank slate returns two, which is a property of the function and
    not of any one payload."""
    src = (JS / "gig-modal.js").read_text()
    at = src.index("function _availabilityBtn")
    body = src[at:src.index("\n}", at)]
    assert "id=\"gmUnavailBtn\"" not in body, (
        "the retired withdraw button is back, making three")
    # The decline is appended to the unanswered arm and returned alone by
    # the `already` arm; the declined arm returns the offer alone.
    assert "return _cantPlay;" in body, (
        "an act that said yes is no longer offered the way to change it")
    assert body.count("_cantPlay") <= 3, (
        "more than one place builds or appends the decline button")


def test_the_stylesheet_moved_its_cache_buster():
    """A CSS change is not live until every page's `?v=` moves -- and this
    one is a NEW file, so a page that links it without a version is served
    whatever a proxy decides."""
    seen = set()
    for p in sorted(APP.glob("*.html")):
        for m in re.finditer(r"gig-modal\.css\?v=(\d+)", p.read_text()):
            seen.add(int(m.group(1)))
        if "gig-modal.css" in p.read_text():
            assert re.search(r"gig-modal\.css\?v=\d+", p.read_text()), (
                "%s links gig-modal.css with no ?v=" % p.name)
    assert seen, "gig-modal.css is not linked by any page"
    assert len(seen) == 1, "served at %s -- one page kept an older copy" % sorted(seen)


# ── the venue roster, under jsdom ──────────────────────────────────────────

def test_the_venue_roster_cards_and_paging():
    """Drives tests/js/venue_roster_cards_and_paging.js, which mounts the
    REAL roster through `_gmMountVenueRoster` -- the same door the venue edit
    form uses, and the only one that exists for an `open` gig.

    Covers the 2026-11-21 requests: a bordered card per act, 20 on arrival,
    Show More adding 10, the count surviving a re-render of the same gig (a
    Pick re-opens the modal), and each act's response position being stated
    rather than implied by where it sits.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "venue_roster_cards_and_paging.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
