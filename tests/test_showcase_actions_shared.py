""""Email A Venue" and "We Got A Venue" exist once.

Both dialogs are reachable from two places: the gig modal on the artist's
calendar (artist-book-gigs.html) and the cards on artist-showcases.html.
They were written twice, by hand, and drifted — one copy made the address
optional while the other required it, and one wrote the announcement for
the artist while the other left an empty box. Extracted to
app/static/js/showcase-actions.js on 2026-11-10.

These tests exist because the drift is invisible: each page looked right
on its own.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"
SHARED = JS / "showcase-actions.js"
CAL = JS / "artist-external-gigs.js"
BOOK = ROOT / "app" / "artist-book-gigs.html"
# 2026-12-01: the Showcases UI moved into a tab on the artist's calendar.
# `artist-showcases.html` is a redirect now, so "the Showcases page" in
# every test below means the panel's script plus the page that hosts its
# markup. Read as one text because these tests ask "does the Showcases UI
# say X", and which of the two files says it is not their business.
PANEL_JS = ROOT / "app" / "static" / "js" / "artist-showcases-panel.js"
PANEL_PAGE = ROOT / "app" / "artist-book-gigs.html"


class _Both:
    """Enough of `Path` for these tests: `.read_text()` over both files."""

    def read_text(self):
        return PANEL_JS.read_text() + "\n" + PANEL_PAGE.read_text()


PAGE = _Both()


def test_both_pages_load_the_shared_module():
    for page in (BOOK, PAGE):
        assert "showcase-actions.js" in page.read_text(), page.name


def test_the_module_loads_before_the_calendar_script_that_calls_it():
    """window.GfShowcase has to exist by the time artist-external-gigs.js
    runs. Both are classic scripts, so order on the page is the contract."""
    src = BOOK.read_text()
    assert src.index("showcase-actions.js") < src.index("artist-external-gigs.js?v")


def test_neither_caller_builds_its_own_dialog():
    """The giveaway is a field id. If either page starts declaring its own
    venue/address inputs again, the copies are back."""
    for page in (CAL, PAGE):
        src = page.read_text()
        for own in ("lv-venue", "lv2-venue", "vp-email", "vp2-email",
                    "announce-venue\", {", "announce-venue', {"):
            assert own not in src, (page.name, own)


def test_only_the_shared_module_posts_the_announcement():
    """One place builds the body, so one place decides what is required."""
    posters = [p.name for p in JS.glob("*.js") if "announce-venue" in p.read_text()]
    assert posters == ["showcase-actions.js"], posters

    pages = [p.name for p in (ROOT / "app").glob("*.html")
             if "announce-venue" in p.read_text()]
    assert pages == [], pages


def test_the_address_is_required_in_the_only_dialog_there_is():
    src = SHARED.read_text()
    fn = src[src.index("function lockIn("):src.index("async function pitchVenue(")]
    assert 'if (!val("gfsc-address"))' in fn
    assert 'if (!val("gfsc-venue"))' in fn


def test_a_validation_failure_keeps_the_dialog_open():
    """gf-modals treats a `false` return as "stay open" (gf-modals.js:177).
    A dialog that closed on a validation failure would throw away
    everything the artist typed."""
    src = SHARED.read_text()
    assert "return false;" in src[src.index("function fail("):][:400]
    fn = src[src.index("function lockIn("):src.index("async function pitchVenue(")]
    # Every guard returns through fail(), and the close only happens after
    # the POST resolves.
    assert fn.index("apiPostSafe") < fn.index("closeAllModals")


def test_the_headers_are_title_case():
    """Asked for explicitly: "capitalize all words in headers"."""
    src = SHARED.read_text()
    for header in ('"We Got A Venue"', '"Email A Venue"', '"Locked In"',
                   '"Could Not Load"', '"Venue Name"', '"Address"',
                   "<label>City / State</label>",
                   "<label>Anything To Add?</label>",
                   '"Venue Booking Email"', "<label>Your Message</label>"):
        assert header in src, header


def test_the_state_is_a_dropdown_not_free_text():
    """"Calif." and "CA" in the same column is how a town stops being
    searchable. The gig modal uses US_STATES; so does this."""
    src = SHARED.read_text()
    assert "US_STATES" in src
    assert '<select id="gfsc-state"' in src


def test_both_dialogs_force_a_neutral_tone():
    """gf-modals infers a tone from the title and then from the BODY when
    none is given (gf-modals.js:_inferTone). The body these dialogs pass
    is a string carrying this module's own <style> block, and
    "display:block" matches the negative-keyword regex — so a routine form
    came up in the red error livery, stripe and all.

    tone:"" is the documented way to force neutral."""
    src = SHARED.read_text()
    # Every dialog in this module, not a fixed number -- a new one that
    # forgets is exactly the bug.
    dialogs = src.count("window.showStyledModal(")
    assert dialogs >= 3
    assert src.count('tone: ""') == dialogs, (src.count('tone: ""'), dialogs)
    # And the trap is still there, so this is not a stale workaround.
    gfm = (JS / "gf-modals.js").read_text()
    assert "_inferTone(opts.title, messageText)" in gfm
    assert "block(ed)?" in gfm


def test_an_error_clears_when_the_artist_starts_fixing_it():
    """Leaving the complaint up until the next submit reads as "still
    wrong" while they are typing the answer to it."""
    src = SHARED.read_text()
    assert src.count('fail("gfsc-err", "");') >= 3


def _fn(src, name):
    """One JS function, sliced to its own braces.

    "From this definition to the NEXT definition" is the obvious slice and
    it is wrong in a way that only shows up later: inserting a function in
    between silently widens the region, so a test asserting a word is
    ABSENT starts reading the new neighbour's body. That is exactly what
    happened when `walkupLine` landed between `tallyHtml` and `badgeHtml`
    (2026-11-21) -- and the same shape as two fixed-size windows corrected
    in the Python tests the same day.
    """
    at = src.index("function %s(" % name)
    i, depth = src.index("{", at), 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[at:j + 1]
    raise AssertionError("unbalanced braces in %s" % name)


# ── the headcount, as it is shown ─────────────────────────────────────────

def test_the_tally_is_yes_maybe_no_and_nothing_else():
    """"Heads" used to sit beside "said yes" as a fourth figure and
    nobody could say what it was without being told."""
    src = SHARED.read_text()
    fn = _fn(src, "tallyHtml")
    for label in ('"Yes"', '"Maybe"', '"No"'):
        assert label in fn, label
    assert "heads" not in fn.lower()
    assert "said yes" not in fn.lower()
    # Exactly three squares, so a fourth figure cannot creep back in as a
    # `cell(...)` rather than as the word "Heads".
    import re as _re
    assert len(_re.findall(r"cell\(", fn)) == 3, fn


def test_the_split_appears_only_once_somebody_has_walked_up():
    """Counting public replies apart only helps if the artist can see the
    split -- the number is what they carry to a venue, and "40 from my
    list, 12 off my page" is a claim they can defend while "52" is not once
    a stranger can add to it.

    And it must be ABSENT when nobody has: every showcase that predates
    this would otherwise carry a line reading "0 from the public page",
    which is noise about a thing that has not happened.
    """
    src = SHARED.read_text()
    fn = _fn(src, "walkupLine")
    assert "if (!pubReplies) return \"\";" in fn, fn
    # It reads the SERVER's split, not a figure of its own.
    assert "by_source" in fn, fn
    assert "by.public" in fn and "by.list" in fn, fn
    # Heads on both sides: a venue is told how many people, not how many
    # emails, and the two halves must be the same kind of number.
    assert fn.count(".heads") >= 2, fn
    # And the tally renders it.
    assert "walkupLine(tally)" in _fn(src, "tallyHtml")


def test_yes_counts_the_guests_and_no_does_not():
    """Somebody who answers "yes, three of us" counts three -- that is
    the number the artist quotes to a venue. Three people did not say NO
    because one person did, so NO counts replies."""
    src = SHARED.read_text()
    fn = _fn(src, "counts")
    assert "yes: y.heads" in fn
    assert "maybe: m.heads" in fn
    assert "no: n.replies" in fn


def test_the_venue_email_still_spells_both_figures_out():
    """Folding heads into YES is a DISPLAY decision. The pitch to a venue
    is the one place the distinction earns its keep, and it must not have
    been simplified along with the rest."""
    vp = (ROOT / "backend" / "services" / "venue_pitch.py").read_text()
    fn = vp[vp.index("def headcount_line("):]
    fn = fn[:fn.index("\n\n\ndef ")]
    assert "heads" in fn
    assert "replies" in fn


def test_the_number_is_centered_over_its_word():
    """Asked for explicitly. text-align on the cell, not the number, so
    both the figure and the label share one center line."""
    css = SHARED.read_text()
    block = css[css.index("var TALLY_CSS"):css.index("function tallyHtml(")]
    assert "text-align:center" in block.replace(" ", "")


def test_a_gathering_showcase_says_so_and_a_confirmed_one_says_that():
    src = SHARED.read_text()
    fn = src[src.index("function badgeHtml("):src.index("  // ── We Got A Venue")]
    assert "Showcase Gig" in fn
    assert "Confirmed" in fn
    assert 'status === "confirmed"' in fn


# ── the dialogs show what is about to be sent ─────────────────────────────

def test_the_pitch_dialog_mirrors_the_servers_draft():
    """Built in the browser too, because the venue and booker it weaves
    in are typed in that very dialog. Two copies of one sentence, so a
    test holds them to the same shape."""
    js = SHARED.read_text()
    py = (ROOT / "backend" / "services" / "venue_pitch.py").read_text()
    fn = js[js.index("function defaultPitch("):js.index("function signatureHtml(")]
    for phrase in ("and we'd like to play",
                   "We've already asked our own mailing list who would come",
                   "If the night works for you"):
        assert phrase in fn, phrase
        assert phrase in py, phrase
    # And the same rule for the blanks: dropped, not left empty.
    assert 'first ? ("Hi " + first' in fn
    assert 'venue ? (" at " + venue)' in fn


def test_every_written_for_you_box_shows_all_of_itself():
    """An artist who has to scroll a box to find out what GigsFill is
    about to send in their name will not read it, and reading it is the
    one thing they must do here."""
    js = SHARED.read_text()
    assert "textarea.tall { min-height:240px" in js
    # Both long drafts use it.
    assert 'id="gfsc-message" class="tall"' in js      # We Got A Venue
    assert 'id="gfsc-vmessage" class="tall"' in js     # Email A Venue
    assert 'id="gfsc-blast" class="tall"' in js        # Email My List


def test_the_artists_own_details_are_shown_before_they_send():
    """A stale phone number is worth catching before it reaches a booker,
    not after."""
    js = SHARED.read_text()
    fn = js[js.index("function signatureHtml("):js.index("async function pitchVenue(")]
    assert "contact.phone" in fn
    assert "contact.email" in fn
    # And it says so when there is nothing to show, rather than printing
    # an empty line.
    assert "no phone or email" in fn


def test_both_outgoing_dialogs_show_the_headcount():
    """The artist is about to quote these numbers to a room, or mail the
    people behind them. Either way they should see them first."""
    js = SHARED.read_text()
    for name in ("function lockIn(", "async function pitchVenue("):
        fn = js[js.index(name):]
        fn = fn[:fn.index("\n  }\n")]
        assert "tallyHtml(" in fn, name


def test_email_my_list_does_not_ask_for_a_subject_up_front():
    """Right nineteen times in twenty. Asking every time is what made
    this dialog feel like being handed a form."""
    js = SHARED.read_text()
    fn = js[js.index("async function emailList("):js.index("  // ── Copy Link")]
    assert "gfsc-subjrow" in fn          # the line of text
    assert "gfsc-subjedit" in fn         # ...with a change link
    assert "last_message" in fn          # and the body is already written


def test_the_showcases_page_uses_the_shared_blast_dialog():
    """It was a second hand-written copy; that is how the other two
    drifted."""
    page = PAGE.read_text()
    assert "GfShowcase.emailList(" in page
    assert "bl-subject" not in page
    assert "bl-message" not in page


# ── who replied ───────────────────────────────────────────────────────────

def _replies_fn():
    src = SHARED.read_text()
    return src[src.index("async function showReplies("):
               src.index("  // ── We Got A Venue")]


def test_the_replies_modal_has_a_tab_per_answer():
    """"Who are my six maybes" used to mean reading past the fourteen
    yeses in one mixed list."""
    fn = _replies_fn()
    assert 'ANSWERS.indexOf(answer) >= 0 ? answer : "yes"' in fn
    assert "gfsc-tabs" in fn
    assert "data-pane" in fn


def test_the_tabs_carry_the_same_numbers_as_the_squares():
    """Both from counts(), so a tab cannot say 6 while the square it was
    opened from says 4."""
    fn = _replies_fn()
    assert "counts(d.tally)" in fn
    assert "{ yes: c.yes, maybe: c.maybe, no: c.no }" in fn


def test_a_tally_square_is_a_button_only_when_it_can_open_something():
    """The hover card is a tooltip. Squares that look clickable there
    would be offering a click that does nothing."""
    js = SHARED.read_text()
    fn = _fn(js, "tallyHtml")
    assert "var live = showcaseId != null;" in fn
    assert "if (!live) return '<div" in fn
    assert 'data-sc="' in fn and 'data-a="' in fn


def test_the_hover_card_asks_for_the_static_version():
    """One argument, and getting it wrong is silent."""
    ext = (ROOT / "app" / "static" / "js" / "artist-external-gigs.js").read_text()
    hover = ext[ext.index("function _hoverPayload("):]
    hover = hover[:hover.index("\n  }\n")]
    assert "tallyHtml(sc.tally)" in hover          # no id -> plain divs
    assert "tallyHtml(sc.tally," not in hover


def test_the_gig_modal_and_the_card_ask_for_the_live_one():
    ext = (ROOT / "app" / "static" / "js" / "artist-external-gigs.js").read_text()
    assert "tallyHtml(d.tally, sc.id)" in ext
    assert "tallyHtml(s.tally, s.id)" in PAGE.read_text()


def test_a_tally_square_carries_no_tooltip():
    """Asked for: "no need for the hover text on the square buttons,
    since they now go somewhere when clicked." A square that opens the
    replies modal explains itself by doing it."""
    js = SHARED.read_text()
    fn = js[js.index("function tallyHtml("):js.index("  /* One delegated")]
    # Comment lines stripped: the note saying the tooltip went is not the
    # thing being checked for.
    code = "\n".join(ln for ln in fn.splitlines()
                     if not ln.strip().startswith("//"))
    assert "title=" not in code, code


def test_the_squares_are_sized_whichever_element_they_are():
    """The sizing rule once matched only `> div`. The moment the squares
    became buttons they lost their width and the labels spilled out."""
    js = SHARED.read_text()
    assert '".gfsc-tally > div, .gfsc-tally > button {"' in js


def test_who_replied_opens_the_same_modal():
    """It was a second list, with its own markup and all three answers
    mixed together."""
    page = PAGE.read_text()
    fn = page[page.index("window.shWho = function"):]
    fn = fn[:fn.index("\n  };")]
    assert 'GfShowcase.showReplies(id, "yes")' in fn
    # The old markup is gone. Stripped of comments, because the note
    # saying it went is not the thing being checked for.
    code = "\n".join(ln for ln in page.splitlines()
                     if not ln.strip().startswith(("//", "/*", "*")))
    assert "sh-rsvp-row" not in code


def test_one_delegated_listener_covers_every_square():
    """The gig modal builds its tally after an async fetch and the
    Showcases page rebuilds its cards on every reload, so per-element
    binding would miss both."""
    js = SHARED.read_text()
    assert 'document.addEventListener("click"' in js
    assert '.gfsc-tally.live button' in js
