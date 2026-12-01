"""The gig-details modal, and the two surfaces that disagreed about a night.

2026-11-17, the owner, looking at a $5–$10 gig as a full-band act:

* *"Full Band has the dollar amount Green, not white like the others. Make all
  the dollar amounts green, that's fine."*
* *"then the text below 'Greyed Lineups are not on your profile...', make this
  text italics and darker grey color and in parenthesis."*
* *"then, down below on Slot 1, the pay shows $10.00, it should show the range
  $5.00-$10.00, so the artist isn't confused on next screen on i thought this
  was a $10 gig, why am I only getting $5."*

And, on being refused a booking for a member conflict: *"i'm getting a member
is unavailable popup, go to availability, and it doesn't show John Carta as
marked off, so not sure what's up. 'Available — nothing marked off.'"*
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODAL = ROOT / "app/static/js/gig-modal.js"
BOOK = ROOT / "app/static/js/artist.book-gigs.js"
CAL = ROOT / "app/static/js/band-calendar.js"
AVAIL = ROOT / "backend/routes/availability.py"


#: for `--color-text-muted`.
MUTED = "#8794a8"

def _ladder_fn():
    js = MODAL.read_text()
    fn = js[js.index("function _payLadderHtml"):]
    return fn[:fn.index("\nasync function renderGigModal")]


def test_a_takeable_rung_prints_its_money_green():
    fn = _ladder_fn()
    assert "var payColor = canTake ? '#22c55e' : '#4b5563';" in fn, (
        "green for the lineups the artist can play; grey for the rest")


def test_a_lineup_off_the_profile_is_greyed_name_and_figure():
    """2026-11-17, the owner: *"'Greyed'...is showing as white now...
    Actually grey them out! Solo/Duo/Trio and the pay... so the user clearly
    sees they are not an option."* Opacity over green read as a washed-out
    green, not as unavailable."""
    fn = _ladder_fn()
    # Built from MUTED, not hard-coded: this literal was re-pinned by hand
    # twice on 2026-12-01 as the token was lightened, and a test that has
    # to be edited for every palette change is a test people stop reading.
    # The STRUCTURE is what matters here -- token for takeable, literal
    # for greyed -- and `test_the_greyed_lineup_is_not_the_muted_token`
    # guards that separation on its own.
    assert (f"var nameColor = canTake ? 'var(--text-muted, {MUTED})' "
            f": '#4b5563';") in fn
    assert "opacity:0.45" not in fn, "one mechanism: a color, not a fade"
    assert 'title="Not on your profile"' in fn


#: The grey "muted" means across this codebase. The modal picked it as its
#: fallback when the owner asked for greyed lineups that read as clearly
#: unavailable, and `gigsfill-modern.css` had already chosen the same value


def test_the_greyed_lineup_is_not_the_muted_token():
    """The separation that lets `--text-muted` be lightened at all.

    `canTake ? var(--text-muted, …) : '#4b5563'` -- so the token is the
    AVAILABLE lineup's name and the greyed one is a hard-coded literal.
    Reading those two backwards produced a recorded caution that
    lightening the token would soften the greyed lineups the owner asked
    to read as clearly unavailable. It cannot: they are not the same
    colour, and this test says so.

    If a future change ever points the greyed state at the token, the
    owner's requirement becomes hostage to a palette value -- which is
    the thing this guards.
    """
    fn = _ladder_fn()
    assert "'#4b5563'" in fn, "the greyed lineup lost its own literal"
    assert "canTake ? 'var(--text-muted" in fn, (
        "the token is no longer the AVAILABLE lineup's colour, so the two "
        "states may now share one")
    greyed = fn[fn.index("var nameColor"):]
    greyed = greyed[:greyed.index("\n")]
    assert greyed.rstrip().endswith("'#4b5563';"), greyed
    assert "--text-muted" not in greyed.split("?")[1].split(":")[1], (
        "the greyed branch now reads the muted token")


def test_the_modal_never_asks_for_an_undefined_color():
    """`--text-muted` used to be defined in NO stylesheet, so every
    `var(--text-muted)` fell through to the inherited `--text` (#f8fafc) --
    which is why eleven "muted" things in this modal, the greyed lineups
    among them, rendered near-white. Every use here carries a fallback.

    2026-12-01: the token IS defined now. A sweep found it asked for 413
    times across the app with no fallback at all, so the pages outside this
    modal had the same bug with no cure -- it is aliased in `gigsfill.css`
    rather than fallback-patched 413 times.

    This test is what the original left behind for that moment: *"if
    someone defines it later this test says so and the fallbacks can go."*
    The fallbacks stay (harmless, and they keep the modal explicit), so
    the assertion that matters is the one below -- the defined value must
    EQUAL the fallback, or defining it silently restyles this modal. The
    first attempt aliased it to `--text-gray`'s #94a3b8 and would have
    lightened the very lineups the owner asked to be unmistakably off.
    """
    js = MODAL.read_text()
    assert "var(--text-muted)" not in js, (
        "a bare var() here should keep its explicit fallback")
    assert js.count(f"var(--text-muted, {MUTED})") >= 10

    defined = {}
    for sheet in ROOT.glob("app/static/css/*.css"):
        for m in re.finditer(r"--text-muted:\s*([^;]+);", sheet.read_text()):
            defined[sheet.name] = m.group(1).strip()
    # Named sheets, not "any sheet": the 413 bare uses are on pages that
    # load `gigsfill.css`, so modern.css defining it rescues none of them.
    # A mutation deleting it from gigsfill.css alone passed the first
    # draft of this assertion.
    for required in ("gigsfill.css", "gigsfill-modern.css"):
        assert required in defined, (
            f"{required} no longer defines --text-muted -- every bare "
            f"`var(--text-muted)` on the pages it serves inherits instead "
            f"of greying, which is the bug this token was added for")
    for name, value in defined.items():
        assert value == MUTED, (
            f"{name} defines --text-muted as {value}, but this modal's "
            f"fallbacks say {MUTED}; defining it to anything else restyles "
            f"the greyed lineups without touching gig-modal.js")


def test_the_note_is_parenthesised_and_quieter():
    fn = _ladder_fn()
    note = fn[fn.index("var note = ''"):fn.index("// Labelled")]
    assert "font-style:italic" in note
    assert "#4b5563" in note, (
        "the same grey as the lineups it describes, so the sentence and its "
        "subject read as one thing")
    assert "'(Greyed lineups are not on your profile." in note
    assert "book.)'" in note, "closing parenthesis"


def test_an_open_slot_shows_the_whole_range():
    """Not the viewer's own rung. One pill reading $10.00 over a Lineup row
    reading $5 to $10 is the confusion, whichever figure is "right"."""
    js = MODAL.read_text()
    fn = js[js.index("function _ladderPayStr"):]
    fn = fn[:fn.index("\n}")]
    assert "_ladderRungsFor(slot, data, true)" in fn
    assert "isVenue)" not in fn.split("{", 1)[1].split("var rungs")[1][:40]


# ── the night that read two ways ──────────────────────────────────────────

def test_a_booking_conflict_is_not_called_a_blackout():
    """A `locked` row is DERIVED from a booking: there is nothing to clear,
    so sending its owner to the availability page was a dead end."""
    js = BOOK.read_text()
    block = js[js.index("if (data.member_blackouts && data.member_blackouts.length)"):]
    block = block[:block.index("const proceedMember")]
    assert "selfBooked = selfRows.filter(b => b.locked)" in block
    assert "isSelfBooked" in block
    booked = block[block.index("if (isSelfBooked) {"):]
    booked = booked[:booked.index("} else if (isSelf) {")]
    assert "You already have a gig that day" in booked
    assert "Cancel Blackout" not in booked, "there is nothing to cancel"
    assert "Book Anyway" in booked, (
        "and it stays soft, like every other member row -- two of your own "
        "bands at 7pm and 8pm is a real night")
    assert "Nothing is marked off on" in booked and "your availability" in booked, (
        "which is the sentence that explains the empty availability page")


def test_the_popup_names_the_band_only_when_it_is_yours():
    js = BOOK.read_text()
    block = js[js.index("const itemsHtml = rowsToShow.map"):]
    block = block[:block.index("}).join('');")]
    assert "b.with_artist" in block
    assert "already booked that day" in block, (
        "the fallback when the band is not named -- a band is never told who "
        "its own members play with elsewhere")


def test_the_server_only_tells_a_member_about_their_own_booking():
    src = AVAIL.read_text()
    fn = src[src.index("def _member_blackouts_for_gig"):]
    fn = fn[:fn.index("\n# ═")]
    assert '"with_artist": p["with_artist"] if _mine else None' in fn
    assert "if _mine:" in fn, (
        "the same fields are filled in when the member ALSO marked the day "
        "off -- that row is theirs too")
    # The privacy rule it rests on is still written down where it is enforced.
    other = src[src.index("def _other_band_commitments"):]
    other = other[:other.index("    rows = db.execute")]
    assert "band A has no business being told" in other


def test_a_night_you_are_playing_is_not_headed_available():
    """The two surfaces disagreed: the booking gate refused on a commitment
    and the availability page led with "Available"."""
    js = CAL.read_text()
    fn = js[js.index("Cal.prototype.showDetail"):]
    fn = fn[:fn.index("Cal.prototype.", fn.index("showDetail") + 40)]
    personal = fn[fn.index('if (this.o.mode !== "band")'):]
    personal = personal[:personal.index("} else {")]
    assert "You are playing this day." in personal
    assert "Available \\u2014 nothing marked off." not in personal, (
        "that headline said the opposite of what the booking gate had just "
        "said about the same night")
    assert "you have not " in personal and "marked the day off" in personal, (
        "both halves: committed by a booking, and nothing marked off")


def test_the_booked_chip_still_names_band_and_venue():
    """It was there all along, under the misleading headline -- and it is the
    thing that actually answers "what's up"."""
    js = CAL.read_text()
    assert "gfbc-gigchip" in js
    chip = js[js.index("var gigLine = bookedToday.length"):]
    chip = chip[:chip.index('        : "";')]
    assert "g.artist_name" in chip and "g.venue_name" in chip


def test_two_gigs_in_a_day_is_an_alert_not_a_gate():
    """2026-11-17, the owner: *"i could play venue A at 12-3pm then another
    venue B on the same day at 7-9pm, this shouldn't limit me to booking. If
    anything, just alert me, hey you already have a gig today, are you sure
    you can play this one too?"* Only the person reading it knows whether two
    sets fit in one day, so it tells them what they already have and asks."""
    js = BOOK.read_text()
    block = js[js.index("if (isSelfBooked) {"):]
    block = block[:block.index("} else if (isSelf) {")]
    assert "You already have a gig that day" in block
    assert "Are you sure you can play this one too?" in block
    assert "Book Anyway" in block
    assert "Never Mind" in block


def test_the_alert_carries_enough_to_judge_by():
    """A band name alone does not answer "do these fit" -- the time and the
    venue do."""
    js = BOOK.read_text()
    items = js[js.index("const itemsHtml = rowsToShow.map"):]
    items = items[:items.index("}).join('');")]
    assert "b.with_venue" in items and "b.with_time" in items
    assert "formatTime12Hour" in items, "12-hour, like every other time shown"
    src = AVAIL.read_text()
    fn = src[src.index("def _member_blackouts_for_gig"):]
    fn = fn[:fn.index("\n# ═")]
    for key in ('"with_venue": p.get("with_venue") if _mine else None',
                '"with_time": p.get("with_time") if _mine else None'):
        assert key in fn, key


def test_nothing_server_side_blocks_a_second_gig_that_day():
    """The member check has always been advisory; the only thing stopping the
    booking was the popup offering no way through."""
    gigs = (ROOT / "backend/routes/gigs.py").read_text()
    pre = gigs[gigs.index('result["member_blackouts"] = _member_blackouts_for_gig'):]
    pre = pre[:pre.index("return result")]
    assert "raise HTTPException" not in pre
    avail = AVAIL.read_text()
    fn = avail[avail.index("def _member_blackouts_for_gig"):]
    fn = fn[:fn.index("\n# ═")]
    assert "raise" not in fn, "it only reports"


def test_an_assigned_slot_never_shows_a_range():
    """2026-11-18, the owner, after booking both slots: *"the Gig Details
    however for each slot is showing the gig range, not the actual pay for
    whatever the artist chose."* Rendering his exact payload showed the
    settled figures, so that was a stale view -- but a range over an artist's
    name reads as "we still don't know what this pays" about a gig that is
    booked, so `artist_id` guards it too."""
    js = MODAL.read_text()
    guard = js[js.index("const _ladderStr = ("):]
    guard = guard[:guard.index(": '';")]
    for test in ("!isBooked", "!isPending", "!slot.booked_lineup",
                 "!slot.artist_id", "slot.deal_type !== 'door'"):
        assert test in guard, test
