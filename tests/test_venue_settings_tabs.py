"""The venue page's Settings tab, and the Preferences sub-tab under it.

2026-11-20, the owner: *"on venue page, change tab Email Settings to just
Settings. add a new tab under this, to the left of email notifications,
and move the two preferences out from email notifications and into this
new tab. call this new tab Preferences"*

Booking policy, fee absorption and booking mode were sitting inside
"Email Notifications", where none of them is about email.
"""
import pathlib
import re
from html.parser import HTMLParser

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "app/venue-create-gigs.html"
INIT_CONTRACTS = ROOT / "app/static/js/venue.contracts.js"
INIT = ROOT / "app/static/js/venue-create-gigs-init.js"

PREF_TOGGLES = ("venue_books_own_lineup",
                "venue_require_same_day_approval",
                "venue_absorbs_artist_fee")


def _pane_of(page, element_id):
    """Which `.ec-subtab-content` pane contains this element id."""
    panes = [(m.group(1), m.start()) for m in
             re.finditer(r'id="(ec-[a-z]+)"', page)]
    panes.sort(key=lambda x: x[1])
    at = page.index(f'id="{element_id}"')
    owner = None
    for name, pos in panes:
        if pos < at:
            owner = name
        else:
            break
    return owner


def test_the_tab_reads_settings_but_keeps_its_id():
    """The label changed; the id must not.

    `switchTab('emailcenter')` is what `?tab=` deep links address
    (CLAUDE.md: the convention on both calendar pages is `?tab=<name>`),
    and the init JS keys its loader off the same string. Renaming the id
    would break both for no visible gain.
    """
    page = PAGE.read_text()
    assert ">Settings</button>" in page, "the tab no longer reads Settings"
    assert "Email Center</button>" not in page, "the old label is still there"
    assert "switchTab('emailcenter', this)" in page, (
        "the tab id changed, which breaks ?tab=emailcenter deep links")
    assert "tabName === 'emailcenter'" in INIT.read_text(), (
        "the init JS keys off a different string than the tab sends")


def test_preferences_is_the_leftmost_sub_tab_and_the_default():
    page = PAGE.read_text()
    subtabs = re.findall(r'switchEmailSubTab\(\'([a-z]+)\', this\)', page)
    assert subtabs, "no sub-tabs found"
    assert subtabs[0] == "preferences", (
        f"Preferences is not leftmost; order is {subtabs}")
    assert "notifications" in subtabs, "Email Notifications disappeared"
    assert subtabs.index("preferences") < subtabs.index("notifications")

    # Exactly one sub-tab button starts active, and it is this one.
    actives = re.findall(
        r'class="ec-subtab active" onclick="switchEmailSubTab\(\'([a-z]+)\'',
        page)
    assert actives == ["preferences"], (
        f"expected Preferences to be the default; active: {actives}")
    # And exactly one pane is pre-opened, matching it.
    open_panes = re.findall(
        r'class="ec-subtab-content active" id="ec-([a-z]+)"', page)
    assert open_panes == ["preferences"], (
        f"the open pane does not match the active tab: {open_panes}")


def test_the_policy_toggles_live_in_preferences_now():
    """All three, not two: booking mode landed in Booking Policies earlier
    the same day, and they are one category."""
    page = PAGE.read_text()
    for tid in PREF_TOGGLES:
        assert f'id="{tid}"' in page, f"{tid} vanished in the move"
        pane = _pane_of(page, tid)
        assert pane == "ec-preferences", (
            f"{tid} is in {pane}, not ec-preferences — it is not an email "
            f"setting")
    assert "Booking Policies" in page
    assert page.count("Booking Policies</div>") == 1, (
        "the section header was duplicated by the move")


def test_each_pane_can_confirm_its_own_save():
    """`#emailNotifSaveIndicator` stayed behind in the notifications pane,
    so after the move those three toggles flashed "Settings Saved" inside
    a HIDDEN pane — the venue got no feedback at all. One class, one
    helper, flashed wherever it lives."""
    page = PAGE.read_text()
    assert page.count('class="gf-save-indicator"') >= 2, (
        "only one save indicator, so one of the panes confirms nothing")
    # 2026-11-24: `ec-inviteartists` is no longer one of these panes.
    # Invited Artists moved onto the My Artists tab, at the owner's
    # request -- *"so anthing dealing with Artists are on one page"* --
    # so the list is read from the PAGE rather than restated here. A
    # hard-coded pane that no longer exists raised ValueError from
    # `page.index`, which reads as a broken test rather than a moved
    # section.
    import re as _re
    panes = _re.findall(r'id="(ec-[a-z]+)"', page)
    assert "ec-inviteartists" not in panes, (
        "Invited Artists is back under Settings; it belongs on My Artists")
    for pane in ("ec-preferences", "ec-notifications"):
        assert pane in panes, (pane, panes)
        i = page.index(f'id="{pane}"')
        later = [page.index(f'id="{p}"') for p in panes
                 if page.index(f'id="{p}"') > i]
        j = min(later) if later else len(page)
        assert "gf-save-indicator" in page[i:j], (
            f"{pane} has no save confirmation of its own")

    js = INIT.read_text()
    assert "_flashSaved" in js, "no shared flash helper"
    assert "getElementById('emailNotifSaveIndicator')" not in js, (
        "a saver still targets the indicator by id, so it confirms in "
        "whichever pane happens to hold that one element")


def test_the_toggles_still_load_and_save():
    """The move must not have orphaned the wiring. The loader runs on the
    TOP-LEVEL tab, not per sub-tab, so opening Settings populates all
    three regardless of which sub-tab is showing."""
    js = INIT.read_text()
    for tid, saver in (
        ("venue_books_own_lineup", "saveVenueBookingMode"),
        ("venue_require_same_day_approval", "saveVenueRequireSameDayApproval"),
        ("venue_absorbs_artist_fee", "saveVenueAbsorbsArtistFee"),
    ):
        assert tid in js, f"{tid} is never read by the init JS"
        assert saver in js, f"{saver} is gone"
        assert f"window.{saver} = {saver};" in js, (
            f"{saver} is not exposed globally, so its inline onchange "
            f"handler cannot reach it")
    assert "loadVenueEmailNotifications(vid)" in js


def test_the_markup_still_parses():
    """A block move is the easiest way to leave an unbalanced div, and the
    symptom would be the rest of the tab rendering inside it."""
    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth = 0
            self.min_depth = 0

        def handle_starttag(self, tag, attrs):
            if tag == "div":
                self.depth += 1

        def handle_endtag(self, tag):
            if tag == "div":
                self.depth -= 1
                self.min_depth = min(self.min_depth, self.depth)

    p = P()
    p.feed(PAGE.read_text())
    assert p.min_depth == 0, (
        f"more </div> than <div> at some point (min depth {p.min_depth}) — "
        f"the move closed a container it did not open")
    assert p.depth == 0, (
        f"{p.depth} unclosed <div> at end of document — the moved block "
        f"left a container open")


def test_every_inline_handler_is_reachable_from_the_browser():
    """2026-11-20: the Preferences toggle did not save, and the cause was
    reachability rather than logic.

    The page shipped `onchange="saveVenueBookingMode()"` while still
    requesting `venue-create-gigs-init.js?v=19` — the version that
    predates the function. The handler hit a `ReferenceError` and died
    silently, which is how a toggle looks when nothing is wrong with the
    code.

    An inline handler is resolved on `window`, so a function that is
    merely declared in a module is not enough: it has to be exported.
    This checks every handler the page uses against the scripts the page
    actually loads.

    **What it cannot check**, stated so nobody trusts it too far: a STALE
    `?v=`. The file on disk always has the function, so the repo cannot
    tell that a browser is being served an older copy. Only moving the
    version does that — see `test_the_scripts_are_cache_busted` below.
    """
    import re

    page = PAGE.read_text()
    # The scripts this page loads, in order.
    srcs = re.findall(r'src="/app/static/js/([a-z0-9.-]+\.js)', page)
    loaded = {}
    for name in srcs:
        f = ROOT / "app/static/js" / name
        if f.exists():
            loaded[name] = f.read_text()
    # Plus the page's OWN inline <script> blocks. Several handlers are
    # defined there (`window.openVenueCreateGigsList`), and leaving them
    # out made this test report a working handler as broken -- which is
    # how a guard gets muted.
    loaded["<inline>"] = "\n".join(
        re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", page, re.S))

    names = set(re.findall(
        r'on(?:click|change|input|submit)="([A-Za-z_][A-Za-z0-9_]*)\(', page))
    names -= {"if", "return", "this"}          # inline expressions, not calls

    missing = []
    for fn in sorted(names):
        # Reachable means on `window`, since that is how an inline
        # attribute resolves it.
        exported = any(
            re.search(rf"window\.{re.escape(fn)}\s*=", src)
            or re.search(rf"window\.{re.escape(fn)}\s*=\s*(async\s+)?function", src)
            for src in loaded.values())
        # A top-level `function foo()` in a NON-module script is also on
        # window, so accept that too.
        declared_global = any(
            re.search(rf"^(async )?function {re.escape(fn)}\s*\(", src, re.M)
            for src in loaded.values())
        if not (exported or declared_global):
            missing.append(fn)
    assert not missing, (
        "these inline handlers are not reachable from the browser, so "
        "clicking them is a silent ReferenceError:\n  "
        + "\n  ".join(missing))


def test_the_scripts_are_cache_busted():
    """The other half, and the one that actually bit.

    CLAUDE.md and repeated experience: the cache-buster IS the deploy.
    `venue-create-gigs-init.js` carries the Preferences save handlers, so
    its version has to be at or past the one that introduced them —
    v=19 is the copy without `saveVenueBookingMode`.
    """
    import re

    page = PAGE.read_text()
    m = re.search(r"venue-create-gigs-init\.js\?v=(\d+)", page)
    assert m, "the init script is not cache-busted at all"
    assert int(m.group(1)) >= 20, (
        f"the page asks for {m.group(0)}; v=19 and below predate "
        f"saveVenueBookingMode, so the Preferences toggle is a silent "
        f"ReferenceError in any browser holding that copy")
    assert "saveVenueBookingMode" in INIT.read_text(), (
        "the handler the page calls does not exist in the file it loads")


def test_cancelling_the_pdf_dialog_undoes_nothing():
    """2026-11-24, the owner: *"if i choose upload pdf contract option,
    file browser dialog opens, if i just cancel that... the page goes
    back to the start with Require artist to sign...unchecked. it should
    stay on the page and user should click the 'upload Contract PDF' text
    to open the file browser dialog again."*

    What was there tried to DETECT the cancel: a `fileSelected` flag, a
    200ms timer to open the dialog, a window `focus` listener, and a
    500ms timer inside that -- and on cancel it blanked the type, deleted
    the contract and reset the section. Three timers deciding somebody had
    changed their mind when they had only closed a dialog.

    A pdf_upload contract with no file yet is a real state a venue can
    come back to, not a mistake to roll back.
    """
    js = INIT_CONTRACTS.read_text()
    # None of the cancel-detection machinery survives.
    for gone in ("onFocusBack", "window.addEventListener('focus'",
                 "if (!fileSelected"):
        assert gone not in js, (
            "the cancel-detection machinery is back: %r" % gone)
    # The dialog still opens as a convenience on first choosing the type.
    # Anchored on THIS block's own condition: a bare "type ===
    # 'pdf_upload'" matches `renderContractState` first, several hundred
    # lines earlier, and the stanza read from there is a different
    # function entirely.
    i = js.index("if (type === 'pdf_upload' && !(currentContract")
    stanza = js[i:i + 400]
    assert "pdfInput.click()" in stanza, stanza[:300]
    # ...and nothing in that stanza deletes or blanks anything.
    for destructive in ("deleteContract", "typeSelect.value = ''",
                        "reqToggle.checked = false"):
        assert destructive not in stanza, (
            "cancelling would still undo the venue's choice: %r" % destructive)


def test_the_upload_text_is_the_way_back_in():
    """The owner's own suggestion, and what makes undoing nothing safe:
    after a cancel the venue must have an obvious second try."""
    page = PAGE.read_text()
    i = page.index('id="contractPdfUploadRow"')
    row = page[i:page.index("</div>", page.index("UPLOAD CONTRACT PDF", i))]
    assert "contractPdfInput').click()" in row, row[:300]
    assert "UPLOAD CONTRACT PDF" in row


def test_enforcement_is_derived_in_one_place():
    """Five branches used to set enforcement themselves, and some changed
    the thing enforcement depends on AFTER deciding -- which is how the
    cancel path came to lock the page. One function reads the DOM; every
    branch calls it."""
    import re
    js = INIT_CONTRACTS.read_text()
    lines = js.split("\n")
    rogue = []
    for i, l in enumerate(lines, 1):
        if not re.search(r"\b(startEnforcement|stopEnforcement)\(\)", l):
            continue
        if "function " in l:
            continue
        ctx = next((re.search(r"(?:async )?function (\w+)", lines[j]).group(1)
                    for j in range(i - 1, -1, -1)
                    if re.search(r"(?:async )?function (\w+)", lines[j])), "?")
        if ctx != "reconcileContractState":
            rogue.append("%s:%s" % (ctx, i))
    assert not rogue, (
        "these decide enforcement outside the one rule: %s" % rogue)
    assert js.count("reconcileContractState()") >= 5, (
        "the branches are not routed through it")

def test_the_state_machine_answers_correctly_in_a_browser():
    """Drives `tests/js/contract_settings_state_machine.js`.

    `test_enforcement_is_derived_in_one_place` above pins the STRUCTURE:
    no branch may decide enforcement outside `reconcileContractState`.
    What it cannot say is what the rule answers, and a mutation pass on
    2026-11-24 proved the difference -- deleting the `if (!_ccLoaded)
    return [];` line, which is the live "i refreshed, now i can't
    navigate anywhere" bug exactly, left the whole suite green. The JS
    half runs the predicates against a real DOM.
    """
    import subprocess
    res = subprocess.run(
        ["node", "tests/js/contract_settings_state_machine.js"],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr
