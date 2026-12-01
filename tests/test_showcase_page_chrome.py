"""The ways in and out of the Showcases UI, and the public page's chrome.

Reported by the owner: "Back to my calendar" dumped them on the login
screen with no way back in, the logo did nothing, the tooltips were the
browser's white boxes, and the public page's wordmark read "FILL".

**2026-12-01: Showcases is a TAB on the artist's calendar.** The owner,
having asked that morning for it in the tab row: *"embed s pnel"*. So
`app/artist-showcases.html` is a redirect, the markup lives in
`artist-book-gigs.html#showcases-tab` and the logic in
`artist-showcases-panel.js`.

That retired four tests in this file and rewrote four more, and the
distinction is worth stating because "the test broke, repoint it" is the
wrong move half the time here:

  * BACK BUTTON, LOGO, the four header buttons, the shared stylesheets --
    these were about a standalone page having the same chrome as its
    siblings. There is no standalone page. The chrome is the calendar
    page's, tested by the calendar page's own suites, and asserting it
    twice from here would be a second place to be wrong. Retired, and
    replaced by the two things that are genuinely new: the redirect
    carries the act, and the tab opens the panel.
  * THE CONTACT HEADING, THE PANEL TOKENS, THE TOOLTIPS -- these were
    about the Showcases UI itself, which merely moved. Repointed.

The behavioral half is `tests/js/the_showcases_tab_is_the_only_copy.js`,
which drives the real panel in jsdom: nothing fetches until the tab is
opened, opening twice does not re-fetch, and the markup's ids are the
ones the script looks for.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REDIRECT = ROOT / "app" / "artist-showcases.html"
PANEL_JS = ROOT / "app" / "static" / "js" / "artist-showcases-panel.js"
PANEL_PAGE = ROOT / "app" / "artist-book-gigs.html"
PUBLIC = ROOT / "app" / "showcase.html"
APP = ROOT / "app"


def ui():
    """The Showcases UI as one text: its script and the page hosting it.

    These tests ask "does the Showcases UI say X"; which of the two files
    says it is not their business.
    """
    return PANEL_JS.read_text() + "\n" + PANEL_PAGE.read_text()


def test_the_tooltips_are_the_branded_ones():
    """Every other app page loads gf-tooltip.js, which promotes title=
    attributes to the dark/purple tooltip. Without it this UI drew the
    browser's own white box next to a dark one -- and the panel's markup
    is full of title= attributes."""
    assert "gf-tooltip.js" in PANEL_PAGE.read_text()


def test_the_public_page_uses_the_dark_background_wordmark():
    """gigsfill-logo_light.png is the LIGHT-background variant: its GIGS
    is dark, so on this page's #0f1419 it vanished and the wordmark read
    "FILL"."""
    src = PUBLIC.read_text()
    assert "gigsfill-logo_light.png" not in src
    assert "gigsfill-logo.png" in src


def test_the_public_page_offers_a_button_not_an_instruction():
    """"Send them this page" was a sentence with nothing to press, and
    the artist's reach is the entire point of a showcase."""
    src = PUBLIC.read_text()
    assert 'id="share"' in src
    assert "navigator.share" in src        # the native sheet on a phone
    assert "clipboard.writeText" in src    # ...and a fallback everywhere else
    # Not in the rendered copy. The comment explaining why it went is
    # fine; a string the page prints is not.
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.strip().startswith("//"))
    assert "Send them this page" not in code


def test_the_answer_screen_has_no_emoji():
    """A party popper over "Noted" is the site being pleased with itself
    at somebody who just said they cannot come."""
    src = PUBLIC.read_text()
    done = src[src.index("function done(data)"):]
    done = done[:done.index("async function load()")]
    for emoji in ("\\u{1F389}", "\\u{1F44B}", "🎉", "👋"):
        assert emoji not in done, emoji


def test_the_contact_list_is_named_and_counted_plainly():
    """2026-11-11, the owner: "'1 total, 1 mailable', what is this 1
    mailable? they should all be mailable, remove this." The heading
    carries the number and nothing else; an unsubscribe or a hard bounce
    is the list working as it should, not a statistic for a heading."""
    src = ui()
    assert '<h2>My Email List <span id="contactCount"' in src
    line = src[src.index('$("contactCount").textContent'):]
    line = line[:line.index(";") + 1]
    assert "cPage.total" in line
    assert "mailable" not in line, line
    assert "total," not in line, line


def test_the_panel_uses_the_sites_container_and_panels():
    """`<main class="container sh-wrap">` is gone with the standalone page
    -- a tab panel already sits inside the calendar's container and takes
    its vertical rhythm from `.tab-content`. What survives is the part
    that was never about the page: the blocks are the site's panels, in
    the site's tokens."""
    src = ui()
    assert 'class="panel sh-panel"' in src
    assert "'<div class=\"panel sh-card '" in src
    # gigsfill.css has no `.panel` rule -- each page declares it -- and
    # this one is SCOPED, because ten other elements on the calendar page
    # carry that class. An id (1,0,0) also beats the page's own
    # `.tab-content section.panel` (0,2,1), so the panel's blocks keep
    # their own padding instead of silently taking the tab's.
    block = src[src.index("#showcases-tab .panel, .sh-panel, .sh-card {"):]
    block = block[:block.index("}")]
    assert "var(--card)" in block
    assert "var(--border)" in block


def test_the_calendar_links_to_the_showcases_page():
    """Asked for: a Showcase Gigs button, to the left of Show All Booked
    Gigs."""
    book = (APP / "artist-book-gigs.html").read_text()
    assert 'id="artistShowcasesBtn"' in book
    assert (book.index('id="artistShowcasesBtn"')
            < book.index('id="artistShowAllBookedBtn"'))
    assert "/app/artist-showcases.html" in book


# ── Showcases in the tab row (2026-12-01) ────────────────────────────────

def _tab_row(src, prose=True):
    """The `.tabs` div's innerHTML, sliced to its delimiter so a fixed
    window cannot truncate it (CLAUDE.md: never slice to a count).

    `prose=False` strips the HTML comments first, and that is not
    tidiness. The order check below used to fall back to a bare
    `row.index(name)`, and the comment in this very row quotes the
    owner's *"put it to the right of Payments"* -- so deleting the
    Payments BUTTON left the word in place and the test passed on a tab
    row with a tab missing. A scan that can match its own documentation
    is measuring the documentation.
    """
    import re
    i = src.index('<div class="tabs">')
    row = src[i:src.index("</div>", i)]
    return row if prose else re.sub(r"<!--.*?-->", "", row, flags=re.S)


def test_showcases_sits_in_the_tab_row_not_the_header():
    """The owner: *"Showcases in the upper right corner header, let's move
    this to its own tab on the main header and put it to the right of
    Payments."*

    It was a `.btn ghost` beside Edit Artist Profile -- the row for the
    things you visit once -- and an act goes back to this all week. It
    was an ANCHOR in the tab row for a few hours; *"embed s pnel"* made
    it a real panel the same day, so the assertion is on the tab's name
    rather than on an element id that has now been two different things.
    """
    src = (APP / "artist-book-gigs.html").read_text()
    row = _tab_row(src, prose=False)
    assert ">Showcases" in row, (
        "no Showcases entry inside the .tabs row")
    # An HREF, not the string. The page's own CSS comment says "Moved
    # here verbatim from `artist-showcases.html`", and a bare `in head`
    # matched it -- the substring trap CLAUDE.md records, and the fifth
    # time it has bitten in this repo in a day.
    import re
    head = src[:src.index('<div class="tabs">')]
    links = [h for h in re.findall(r'href=["\']([^"\']*)["\']', head)
             if "artist-showcases" in h]
    assert not links, (
        "there is still a Showcases link up in the header, so there are "
        "two ways to the same place and one of them leaves the page: "
        + ", ".join(links))


def test_the_tab_order_is_the_one_asked_for():
    """*"...put it to the right of Payments. Then, move Availability tab
    next to it, then, Users, then, Legal/Taxes, then Analytics."*

    Pinned as an ORDER rather than a list of names: the complaint was
    about position, and a reordering pass that happens to keep all nine
    names is exactly what this is for.
    """
    row = _tab_row((APP / "artist-book-gigs.html").read_text(), prose=False)
    wanted = ["Calendar", "Activity Center", "My Venues", "Payments",
              "Showcases", "Availability", "Users", "Legal/Taxes",
              "Analytics"]
    # Every label sits directly after the tag's `>`, and there is no
    # fallback on purpose -- see `_tab_row`. A missing tab is a failure
    # here, not a pass.
    missing = [w for w in wanted if ">" + w not in row]
    assert not missing, "no tab reads " + ", ".join(missing)
    at = [row.index(">" + w) for w in wanted]
    assert at == sorted(at), (
        "the tabs are out of order: "
        + ", ".join(w for _, w in sorted(zip(at, wanted))))


def test_the_showcases_tab_has_a_panel_to_switch_to():
    """A tab wired to `switchTab` with no panel is a DEAD BUTTON.

    `switchTab` resolves the panel first and returns when there is none
    (the blank-page fix of 11-17/11-18), so `switchTab('showcases')`
    without `#showcases-tab` would do nothing at all, silently -- the
    exact failure shape this repo keeps finding. Either it is a link out,
    or the panel exists; it cannot be neither, and it is the panel now.
    """
    src = (APP / "artist-book-gigs.html").read_text()
    row = _tab_row(src, prose=False)
    tab = row[row.index(">Showcases") - 400:row.index(">Showcases") + 12]
    if "switchTab('showcases'" in tab:
        assert 'id="showcases-tab"' in src, (
            "wired to switchTab with no panel to switch to")
        # The SCRIPT TAGS, in load order -- not the bare strings. The
        # first version of this compared `src.index(...)` of two
        # filenames, and the page's own comment above the tag says
        # "After `showcase-actions.js`, which it calls for the tally";
        # deleting the real tag left that sentence matching, earlier in
        # the file, and the mutant survived. The substring trap, which has
        # now bitten six times in this repo in a day: assert on the thing,
        # never on a string that the prose about the thing also contains.
        import re
        loaded = re.findall(r'<script\s+src="([^"]+)"', src)
        names = [u.split("/")[-1].split("?")[0] for u in loaded]
        assert "artist-showcases-panel.js" in names, (
            "the panel has markup and no logic")
        assert "showcase-actions.js" in names, (
            "the panel's tally, replies modal, pitch dialog and delete "
            "warning all come from showcase-actions.js, which this page "
            "does not load")
        assert (names.index("showcase-actions.js")
                < names.index("artist-showcases-panel.js")), (
            "the panel loads before the module it depends on: "
            + " ".join(names))
    else:
        assert "href=" in tab and "artist-showcases" in tab, tab


# ── what replaced the four retired chrome tests (2026-12-01) ──────────────

def test_the_retired_page_is_a_redirect_and_carries_the_act():
    """`artist-showcases.html` must keep working and must not be a second
    copy.

    Four kinds of link already point at it and not all are ours to change:
    the headers on `artist-edit.html` and `venue-discovery.html`, the
    `showcases_url` in every pitch email already in a venue's inbox, and
    whatever an artist bookmarked. Deleting the file breaks all four;
    leaving the UI in it is the Email Center trap CLAUDE.md records -- a
    page and a tab running the same code, one of them dead and drifting.

    It carries `?artist_id=` straight through, because arriving at the
    calendar without one bounces the visitor to the LOGIN SCREEN. That is
    the same bug this file was opened for: a button labelled "back to my
    calendar" that logged you out.
    """
    src = REDIRECT.read_text()
    assert "location.replace" in src, "not a redirect"
    assert "tab=showcases" in src, "lands on the calendar's default tab"
    assert "artist_id=" in src, (
        "drops the act, so the calendar bounces the visitor to login")
    # Not a second copy: none of the panel's own ids are here.
    for leftover in ("contactsList", "pasteBox", "contactPager", "#list"):
        assert leftover not in src, leftover
    # `replace`, not `assign` -- otherwise Back from the calendar lands
    # here and bounces forward again, which is a page you cannot leave.
    assert "location.assign" not in src
    assert "location.href =" not in src


def test_the_redirect_still_resolves_an_act_when_the_link_has_none():
    """A bookmark saved before this was a tab has no `?artist_id=`, so the
    redirect resolves the account's first act rather than landing on a
    calendar with no id -- which bounces the visitor to the login screen.

    THIS IS A GUESS AND THE FILE NOW SAYS SO. The original comment argued
    it was safe because `artists[0]` is "the SERVER's own fallback too, so
    the two cannot disagree". That is agreement with `_artist_for_user`,
    not correctness, and the same sentence would have excused the
    unscoped `/api/showcases` fetch the panel was fixed for the same day.
    It is tolerable only for a bookmark, where no act is available, and
    only because the destination prints the act it resolved and offers the
    switcher. Anything that can know the act must stamp it -- which is
    what `test_every_link_to_the_showcases_page_carries_the_act` enforces.
    """
    src = REDIRECT.read_text()
    assert "/api/me" in src
    assert "artists" in src
    # The file must not re-acquire the claim that the guess is safe.
    assert "cannot disagree" not in src, (
        "the redirect is arguing that matching the server's lowest-id "
        "fallback makes the guess correct; it does not")


def test_every_link_to_the_showcases_page_carries_the_act():
    """One user owns several acts, so a link to one act's showcases must
    name it.

    Found 2026-12-01 while answering *"not sure about artist-showcases
    .html, is this an issue?"*. The redirect itself was fine; ONE inbound
    link was not. `venue_pitch._artist_reply_vars` built
    `showcases_url` as the bare path, and that email goes to the **artist**
    (its buttons read "Open my showcases" and "Email another venue") and is
    ABOUT one specific act -- a room replied to one of them. With no id the
    redirect falls back to `/api/me` -> `artists[0]`, the account's LOWEST
    artist id, so a user with three bands could be told a venue had replied
    and then be shown another band's list. Every other link in the tree
    stamped the id already; this was the only one that could not be fixed
    by the visitor, because it is in mail already sent.

    Asserting on the SOURCE and not on a rendered email on purpose: the
    bug is a missing query string in one expression, and a template render
    would also pass with the id supplied by some other var.
    """
    import pathlib as _pl
    import re
    root = _pl.Path(__file__).resolve().parents[1]
    bare = []
    for rel in ("backend/services/venue_pitch.py",
                "app/static/js/artist-external-gigs.js",
                "app/static/js/artist-edit-init.js",
                "app/static/js/venue-discovery-init.js",
                "app/static/js/artist-book-gigs-init.js"):
        src = (root / rel).read_text()
        # Strip comments first: the redirect reasoning is quoted in prose
        # in several of these, bare path included. The same
        # comments-are-not-code trap that bit this file's own sweep twice.
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        code = re.sub(r"^\s*(#|//|\*).*$", "", code, flags=re.M)
        # Close JS string-concatenation seams, or the window below ends at
        # a `' +` and reports a link that DOES stamp the act.
        # `artist-external-gigs.js` writes it as
        #     '...artist-showcases.html' + '?artist_id=' + _artistId
        # which is correct and was the first thing this test accused.
        code = re.sub(r"['\"]\s*\+\s*['\"]", "", code)
        for m in re.finditer(r"artist-showcases\.html(.{0,16})", code):
            tail = m.group(1)
            if "artist_id" not in tail:
                bare.append("%s: ...artist-showcases.html%s" % (rel, tail))
    assert not bare, (
        "these link to the showcases page without naming the act, so the "
        "redirect falls back to the account's lowest artist id: %s" % bare)


def test_the_panel_is_reachable_and_loads_nothing_until_it_is_opened():
    """`artist-book-gigs.html` is the heaviest page in the app and most
    visits never open this tab, so the panel's two requests are deferred
    to `switchTab`. The behavioral half -- that nothing is fetched before
    the tab is opened, and that opening twice does not re-fetch -- is
    `tests/js/the_showcases_tab_is_the_only_copy.js`.
    """
    panel = PANEL_JS.read_text()
    assert "window.GfShowcasesPanel" in panel
    assert "function open_()" in panel
    # The init is what calls it.
    init = (APP / "static" / "js" / "artist-book-gigs-init.js").read_text()
    assert "GfShowcasesPanel.open()" in init, (
        "the tab switches to a panel that never loads")
    # And the loads really are behind the gate, not merely wrapped.
    gate = panel[panel.index("function startLoads()"):]
    gate = gate[:gate.index("\n  }") + 4]
    assert "_wanted" in gate, gate


def test_the_panel_does_not_rewire_the_calendars_own_chrome():
    """Three of the eleven globals the standalone page set are already
    taken on the calendar page -- `applyVanityToLinks`, `openInboxModal`
    and `showRecentMessages`. The panel must not redefine any of them, or
    the page's Messages button and vanity links start answering to the
    wrong definition depending on script order.
    """
    import re
    panel = PANEL_JS.read_text()
    # Strip comment SPANS, not comment-looking lines. A `/* */` block's
    # continuation lines do not start with `*` in this file, so a
    # line-based filter left the comment that explains which globals are
    # deliberately NOT redefined -- and the test then failed on the
    # explanation of the thing it was checking. Exactly the loop
    # CLAUDE.md records for `date('now')`: *"a comment or docstring
    # quoting the old comparison is prose"*.
    code = re.sub(r"/\*[\s\S]*?\*/", "", panel)
    code = re.sub(r"(?m)^\s*//.*$", "", code)
    for taken in ("applyVanityToLinks", "openInboxModal",
                  "showRecentMessages", "startUnreadBadgePolling"):
        assert ("window.%s =" % taken) not in code, taken
    # And it does not reach for the retired page's header elements.
    for el in ("backBtn", "artistEditBtn", "artistProfileBtn",
               "headerMsgBtn"):
        assert el not in code, el
