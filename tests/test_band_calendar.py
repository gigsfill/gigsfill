"""Band calendar — member days off (2026-10-04).

Replaces three range-entry forms with one grid. The property that matters
most is not in the UI: a member marking a day off must NEVER make the artist
unavailable. A four-piece that also plays as a duo has to stay bookable when
the drummer is away, so member days stay soft and only an explicit, admin-set
band-wide mark hard-blocks.
"""

import re
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "backend" / "db.py"
ROUTES = ROOT / "backend" / "routes" / "availability.py"
JS = ROOT / "app" / "static" / "js" / "band-calendar.js"


def _func(src: str, name: str) -> str:
    """The body of a top-level def, bounded by the next top-level statement
    rather than a fixed character window that comments can push past."""
    i = src.index("def " + name)
    rest = src[i:]
    lines = rest.splitlines(keepends=True)
    out = [lines[0]]
    for ln in lines[1:]:
        if ln.strip() and not ln[0].isspace() and not ln.startswith("@"):
            break
        if ln.startswith("@router."):
            break
        out.append(ln)
    return "".join(out)



def test_a_member_day_off_never_hard_blocks_the_artist():
    """The duo case: drummer out must not take the band off the market.
    Member days live in member_days_off; only artist_availability hard-blocks,
    and the member toggle must not write to it."""
    src = ROUTES.read_text()
    fn = _func(src, "toggle_band_day_off")
    assert "artist_availability" not in fn, "member toggle touches the hard-block table"
    assert "_toggle_day" in fn
    assert "artist_availability" not in _func(src, "toggle_my_day_off")


def test_nothing_can_block_a_whole_band_any_more():
    """2026-10-05: artist-level availability is gone. A band is unavailable
    only in the sense that its members are, and the one derived consequence
    (suppressing an email nobody could accept) lives in member_availability."""
    src = ROUTES.read_text()
    assert "toggle_band_wide_day" not in src
    assert "artist_availability" not in src
    for f in ("backend/routes/gigs.py", "backend/scheduler.py",
              "backend/services/gig_hold.py", "backend/services/open_gig_digest.py"):
        assert "artist_availability" not in (ROOT / f).read_text(), f


def test_member_toggle_requires_membership():
    """Any member may mark themselves off, but only a member."""
    src = ROUTES.read_text()
    fn = _func(src, "toggle_band_day_off")
    assert "_member_ids_for_artist" in fn and "403" in fn


def test_all_bands_scope_uses_zero_not_null():
    """Both SQLite and Postgres treat NULLs as distinct, so a nullable
    artist_id would let the same day be stored twice and the toggle would
    desync from the grid."""
    schema = DB.read_text()
    tbl = schema[schema.index("CREATE TABLE IF NOT EXISTS member_days_off"):]
    tbl = tbl[:tbl.index('"""')]
    assert "artist_id INTEGER NOT NULL DEFAULT 0" in tbl
    idx = schema[schema.index("idx_member_days_off_unique"):][:200]
    assert "user_id, artist_id, day" in idx


def test_deleting_a_user_or_artist_clears_their_days():
    """Orphan rows would attribute days to someone who no longer exists."""
    assert "member_days_off" in (ROOT / "backend" / "routes" / "me.py").read_text()
    assert "member_days_off" in (ROOT / "backend" / "routes" / "admin.py").read_text()
    ed = (ROOT / "backend" / "services" / "entity_delete.py").read_text()
    assert "DELETE FROM member_days_off WHERE artist_id = :aid" in ed


def test_booking_warning_names_who_is_away_and_reads_the_new_table():
    src = ROUTES.read_text()
    fn = _func(src, "_member_blackouts_for_gig")
    assert "member_days_off" in fn
    assert "user_availability" not in fn, "still reading the retired table"
    assert '"name"' in fn and "is_self" in fn


def test_a_member_in_both_scopes_counts_once():
    """Someone can hold a global row and a band row for the same day; the
    booking warning must not list them twice."""
    src = ROUTES.read_text()
    assert "seen" in _func(src, "_member_blackouts_for_gig")


def test_range_entry_is_gone():
    """The forms that collected start/end/reason are removed, along with the
    endpoints that fed them — otherwise a stray POST would write rows the
    calendar never reads."""
    src = ROUTES.read_text()
    for dead in ('@router.post("/api/me/availability")',
                 '@router.put("/api/me/availability/{blackout_id}")',
                 '@router.post("/api/artists/{artist_id}/availability")',
                 '@router.get("/api/artists/{artist_id}/member-availability")'):
        assert dead not in src, dead
    for gone in ("artist-availability.js", "artist-member-availability.js",
                 "user-availability.js"):
        assert not (ROOT / "app" / "static" / "js" / gone).exists(), gone


def test_no_reason_is_collected():
    """It was blank or 'Out of Town', and nobody deciding a booking saw it."""
    src = JS.read_text()
    # Comments explain why it is gone, so look at the code: the toggle sends
    # only a day, and nothing renders or reads a reason.
    body = "\n".join(l for l in src.splitlines()
                     if not l.strip().startswith(("*", "/*", "//")))
    assert "JSON.stringify({ day: day })" in body
    # The FIELD, not the English word: a comment may well say "for the same
    # reason", and a test that cannot tell those apart fails on prose.
    import re
    hits = re.findall(r"\breason\b\s*[:=.]|\.reason\b|\breason\s*\(", body)
    assert not hits, hits


def test_dates_are_local_not_utc():
    """toISOString() is UTC, which puts anyone west of Greenwich on the wrong
    day for most of the evening — the hours a musician actually fills this in."""
    src = JS.read_text()
    body = "\n".join(l for l in src.splitlines()
                     if not l.strip().startswith(("*", "/*", "//")))
    assert "toISOString" not in body
    assert "getFullYear()" in body


# ── Cross-band: booked with one band shows as unavailable to the others ──────

def test_cross_band_conflicts_are_derived_not_stored():
    """Writing these at booking time would mean deleting them again on every
    cancel, decline, date change and roster change. gigs.py has three
    cancellation endpoints that the project's own notes call easy to fix one
    of and miss the others; a stale "unavailable" is worse than none."""
    src = ROUTES.read_text()
    fn = _func(src, "_other_band_commitments")
    assert "SELECT" in fn and "INSERT" not in fn and "DELETE" not in fn, \
        "cross-band conflicts are being written somewhere"
    # And nothing in the booking path writes them either.
    gigs = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    assert "INSERT INTO member_days_off" not in gigs


def test_commitment_statuses_match_the_booking_conflict_check():
    """"Committed" has to mean the same thing here as it does in
    _check_artist_time_conflict, or the calendar and the booking guard
    disagree about whether a slot counts."""
    src = ROUTES.read_text()
    gigs = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    wanted = {"booked", "pending_contract", "awaiting_venue_contract",
              "pending_venue_approval"}
    mod = (ROOT / "backend" / "services" / "member_availability.py").read_text()
    got = set(re.findall(r"'(\w+)'", mod[mod.index("COMMITTED_SLOT_STATUSES"):][:300]))
    assert wanted <= got, got
    # And availability.py uses that constant rather than its own copy.
    assert "COMMITTED_SLOT_STATUSES" in src
    assert "'booked','pending_contract','awaiting_venue_contract','pending_venue_approval'" in gigs


def test_deleted_bands_do_not_create_phantom_conflicts():
    src = ROUTES.read_text()
    fn = _func(src, "_other_band_commitments")
    assert fn.count("deleted_at IS NULL") >= 2


def test_a_cross_band_gig_still_only_warns():
    """Same rule as a clicked day: it names the clash and lets the band book
    anyway. Nothing here may touch the hard-block table."""
    src = ROUTES.read_text()
    assert "artist_availability" not in _func(src, "_other_band_commitments")


def test_the_reason_someone_is_away_is_never_shown():
    """2026-10-05: unavailable is unavailable. Whether a member has a day off
    or a gig with another band changes nothing for the band reading it, and
    band A has no business being told its singer plays with band B.

    2026-11-17 sharpened it rather than loosening it. The owner, refused a
    booking: *"go to availability, and it doesn't show John Carta as marked
    off, so not sure what's up"* -- he was playing that night with another of
    his own bands, and the popup told him he had the date blocked and sent
    him to a page with nothing on it. A person's own booking is not a secret
    from them, so the band name IS fetched now and handed back **only on the
    row about the person asking**. The rule the test protects is unchanged:
    nothing a BAND is told names another band."""
    src = ROUTES.read_text()
    fn = _func(src, "_member_blackouts_for_gig")
    assert "_other_band_commitments" in fn, "cross-band conflicts no longer counted"
    # Gated on the row being the viewer's own, in both places a row is built.
    assert '"with_artist": p["with_artist"] if _mine else None' in fn
    assert "if _mine:" in fn
    assert "other_artist_name" not in fn
    # `_mine` is the identity test, not a looser one.
    assert "_mine = (current_user_id is not None" in fn
    assert 'p["user_id"] == current_user_id)' in fn
    # Every other field a row carries stays band-safe: no venue, no time, no
    # gig id -- only who, and that they cannot clear it.
    rows = fn[fn.index("for p in _other_band_commitments"):]
    for leak in ("gig_id", "start_time"):
        assert leak not in rows, f"{leak} reaches the band"
    # The rule is about what BAND A is told, not what the member sees on their
    # own page: showing someone their own bookings is the point of that screen
    # (2026-10-09). So the check is on the band-calendar payload and panel.
    js = JS.read_text()
    # The band branch of showDetail, bounded by the end of the function.
    band_panel = js[js.index("Identical to the member profile panel"):js.index('var act = "";')]
    for leak in ("artist_name", "venue_name", "Booked with"):
        assert leak not in band_panel, f"the band panel renders {leak}"
    # `locked` is all the band is told: an entry it cannot clear, with no cause.
    assert "meEntry.locked" in band_panel


def test_untoggling_your_day_does_not_erase_a_derived_gig():
    """Otherwise clearing your own day would appear to clear a booking you
    are still committed to."""
    js = JS.read_text()
    fn = js[js.index("Cal.prototype.applyLocal"):]
    fn = fn[:fn.index("Cal.prototype.meId")]
    assert "m.locked" in fn and "if (gig) list.push(gig)" in fn


def test_only_an_email_nobody_could_accept_is_suppressed():
    """The one derived consequence of member availability: when NO member is
    free, the blast and digest skip the date. It cannot hurt a stripped-down
    line-up, because if a duo could play then someone is free and the offer
    still goes out."""
    mod = (ROOT / "backend" / "services" / "member_availability.py").read_text()
    assert "def everyone_off" in mod
    # Expressed as "no member is free", not "every member has a row": the
    # latter is vacuously true for a band with no members.
    assert "NOT EXISTS" in mod and "_free_m" in mod
    assert "_any_m" in mod, "no guard against the zero-member case"
    for f in ("backend/routes/gigs.py", "backend/scheduler.py"):
        src = (ROOT / f).read_text()
        assert "member_days_off" in src, f


def test_the_digest_names_who_is_away():
    """Dropping the artist-level block means the band hears about the gig; the
    email has to say who cannot make it or the band cannot judge the line-up.

    This RENDERS. It used to assert `"Away:" in src` and nothing else, and
    on 2026-12-05 that turned out to be the string sitting in
    `_render_digest_email` -- the LEGACY renderer, off the send path since
    2026-08-24. `build_digest_for_user` had been computing `members_off`
    per row and handing it to a renderer that dropped it, so no digest had
    ever named who was away, and this test reported the feature as present
    the whole time. A source-text assertion cannot tell a live code path
    from a dead one; only output can. Deleting the dead renderer is what
    made it go red.
    """
    from backend.services.open_gig_digest import _render_digest_email_live
    src = (ROOT / "backend" / "services" / "open_gig_digest.py").read_text()
    assert "members_off_by_date" in src, "the data is no longer computed"

    row = {
        "date": "2026-07-15", "venue_name": "14 Cannons",
        "city": "Thousand Oaks", "state": "CA",
        "gig_id": 501, "venue_id": 1, "artist_id": 10,
        "members_off": ["Dana Drums", "Ravi Bass"], "slots": [],
    }
    _subj, body = _render_digest_email_live(salutation="Test Band",
                                            rows=[row])
    assert "Away:" in body, "the live digest does not say who is away"
    assert "Dana Drums" in body and "Ravi Bass" in body, body

    # And a date nobody is away on must not carry the label at all -- an
    # empty "Away:" on every row is noise, and would make the assertion
    # above pass for the wrong reason.
    row_clear = dict(row, members_off=[])
    _s2, body2 = _render_digest_email_live(salutation="Test Band",
                                            rows=[row_clear])
    assert "Away:" not in body2, body2


def test_the_calendar_mounts_itself_from_markup():
    """It used to appear only if a separate page-init file called mount().
    When that file was rewritten without a new cache-buster, browsers kept the
    old copy — which still revealed the panel but never mounted anything, so
    the tab rendered empty with no error at all. The element that needs a
    calendar now says so itself."""
    js = JS.read_text()
    assert "data-gfbc-mode" in js and "function autoMount" in js
    assert "DOMContentLoaded" in js
    for page, mode in (("artist-book-gigs.html", "band"), ("user-profile.html", "me")):
        html = (ROOT / "app" / page).read_text()
        assert f'data-gfbc-mode="{mode}"' in html, page


def test_two_callers_cannot_double_mount():
    """Markup and the init file both mount it; whichever runs first wins."""
    js = JS.read_text()
    fn = js[js.index("window.gfBandCalendar = {"):][:600]
    assert "mounted[key]" in fn


def test_edited_page_scripts_carry_a_cache_buster():
    """nginx serves /app/ with max-age=86400, so an edited file with an
    unchanged ?v= is invisible to every returning browser for a day."""
    import re
    for page in ("artist-book-gigs.html", "user-profile.html"):
        html = (ROOT / "app" / page).read_text()
        for src in re.findall(r'<script src="/app/static/js/([^"]+)"', html):
            name = src.split("?")[0]
            if name in ("band-calendar.js", "artist-book-gigs-init.js"):
                assert "?v=" in src, f"{page}: {name} has no cache-buster"


# ── "All dates" snapshot ────────────────────────────────────────────────────

def test_consecutive_days_merge_only_when_the_same_people_are_out():
    """A month grid answers "is the 14th free"; it is poor at "when are we out
    over the next year". The list collapses runs — but merging on date alone
    would print "Nov 14 - Nov 16" across three days that each had a different
    member away, which is simply false."""
    js = JS.read_text()
    fn = js[js.index("function mergeRuns"):]
    fn = fn[:fn.index("\n  Cal.prototype.openList")]
    assert "keyOf" in fn, "runs are merged without comparing who is out"
    assert "last.key === k" in fn
    assert "addDays(last.end, 1) === d" in fn, "merges non-adjacent days"


def test_the_snapshot_asks_for_its_own_range():
    """The grid holds three months; a snapshot is useless if it only lists
    whatever the user happened to page to.

    It starts at the 1st of the current month rather than today — a day
    marked earlier this month is still on the grid, and a list that omitted
    it would not be "all dates" — and runs 13 months so the same month next
    year is inside the window rather than just outside it."""
    js = JS.read_text()
    fn = js[js.index("Cal.prototype.openList"):][:2600]
    assert "_now.getMonth(), 1" in fn, "does not start at the 1st"
    assert "_now.getMonth() + 13, 0" in fn, "not a 13-month window"
    # Month arithmetic, not a day count: day counts drift on leap years and
    # cannot express "the same month next year".
    assert "addDays(from, 365)" not in fn


def test_the_sheet_is_not_parented_to_the_redrawn_grid():
    """render() rewrites root.innerHTML on every toggle, which would tear the
    sheet out from under whoever is reading it."""
    js = JS.read_text()
    fn = js[js.index("Cal.prototype.openList"):][:1800]
    assert "document.body.appendChild(host)" in fn
    assert "this.root.appendChild(host)" not in js


def test_both_calendars_offer_the_list():
    js = JS.read_text()
    assert 'data-list="1"' in js and ">All dates<" in js
    # Available in both modes: it is emitted in the shared header markup, not
    # inside a `this.o.mode === "band"` branch.
    # Bound to the innerHTML construction — the CSS block above it also
    # mentions these class names, so searching the whole file slices backwards.
    tpl = js[js.index("this.root.innerHTML ="):]
    tpl = tpl[:tpl.index('"</div>";') if '"</div>";' in tpl[:4000] else 4000]
    assert "data-list" in tpl, "button is not in the shared header markup"
    # The button itself must not sit inside a mode branch. Other parts of the
    # template legitimately are — the multi-band sub-note, for one — so check
    # only the markup up to the button.
    before = tpl[:tpl.index("data-list")]
    assert 'mode === "band"' not in before, "button is mode-gated"


def test_the_list_uses_columns_not_a_flex_row():
    """With min-width, the longest range ("Sat, Jan 30, 2027 - Mon, Feb 1,
    2027") pushed its own names column right and every line started somewhere
    different. Fixed grid tracks keep the three columns in line."""
    js = JS.read_text()
    rule = js[js.index('".gfbc-li {'):][:420]
    assert "display:grid" in rule and "grid-template-columns:252px" in rule
    assert "min-width:172px" not in js


def test_every_list_row_emits_all_three_cells():
    """A skipped cell slides the next row's content into the wrong column."""
    js = JS.read_text()
    row = js[js.index("return '<div class=\"gfbc-li\">'"):][:460]
    for cls in ("gfbc-li-d", "gfbc-li-n", "gfbc-li-c"):
        assert cls in row, cls
    assert "(who ?" not in row, "names cell is conditional"


def test_each_member_gets_their_own_square():
    """One marker per member on a day, carrying their initials in a color
    that stays the same for them across months."""
    js = JS.read_text()
    rule = js[js.index('".gfbc-dot {'):][:260]
    assert "border-radius:4px" in rule, "still a circle"
    # One span per member in the day cell, not a single merged badge.
    # `squares`, not `shown`, since 2026-11-18: a mark whose only cause is a
    # booking with one of the VIEWER's own bands is replaced by that band's
    # name, so the squares are what is left after those come out.
    assert "squares.map(function (m)" in js
    assert "hueFor(m.user_id)" in js
    assert "var squares = shown.filter(function (m)" in js


def test_inspecting_a_day_does_not_mark_you_off():
    """The panel used to appear only after a click, so the only way to read
    who was away was to mark yourself away and click again to undo it — and
    the help text told people to do exactly that.

    Click stays with the frequent action (marking days in bulk). Reading a day
    moved to hover and keyboard focus, neither of which changes state."""
    js = JS.read_text()
    assert "mouseenter" in js and 'c.addEventListener("focus"' in js
    peek = js[js.index("Cal.prototype.peek"):]
    peek = peek[:peek.index("Cal.prototype.showDetail")]
    # A hovered day must not be recorded as a chosen one, or it would survive
    # the next re-render as though it had been clicked.
    assert "this.selected" not in peek, "hover sets selection"
    assert "onDay" not in peek and "saveFraming" not in peek, "hover writes"
    assert "this.busy" in peek, "hover can redraw mid-save"


def test_the_help_text_no_longer_tells_people_to_click_to_inspect():
    html = (ROOT / "app" / "artist-book-gigs.html").read_text()
    panel = html[html.index('id="availabilitySection"'):]
    panel = panel[:panel.index("</div>", panel.index("bandCalendar"))]
    assert "Click a day to see who" not in panel, "still advertises the destructive path"
    assert "Hover a day" in panel


def test_long_press_inspects_on_touch():
    """Phones and tablets have no hover. Without this the only way to read a
    day is to tap it — which marks you off — then tap again to undo."""
    js = JS.read_text()
    assert "LONG_PRESS_MS" in js
    assert 'addEventListener("touchstart"' in js
    # A finger that moves is a scroll, not a press.
    for ev in ("touchmove", "touchend", "touchcancel"):
        assert f'addEventListener("{ev}"' in js, ev


def test_the_synthetic_click_after_a_long_press_is_swallowed():
    """Touch fires a click on release, which would toggle the day the press
    just revealed — the exact problem the gesture exists to solve."""
    js = JS.read_text()
    blk = js[js.index('c.addEventListener("click"'):][:700]
    assert "self._lpAt" in blk
    # Time-based, not a boolean: if the click never arrives (finger lifts off
    # the grid, page scrolls away) a sticky flag eats the next genuine tap.
    assert "Date.now() -" in blk


def test_touch_press_does_not_trigger_the_ios_callout():
    """iOS offers a copy/selection callout on long press, landing on top of
    the panel being revealed."""
    js = JS.read_text()
    assert "-webkit-touch-callout:none" in js
    assert "touch-action:manipulation" in js
    assert 'addEventListener("contextmenu"' in js


def test_both_pages_tell_touch_users_about_the_gesture():
    for page in ("artist-book-gigs.html", "user-profile.html"):
        html = (ROOT / "app" / page).read_text()
        assert "press and hold" in html, page


def test_both_day_panels_are_the_same_panel():
    """Reported twice, the second time bluntly: the two screens showed
    different things for the same click. The band panel carried a
    "Unavailable:" name list and a paragraph about bookings that the member's
    own panel did not, so they read as two different features.

    Verified as rendered markup too — both panels produce a byte-identical
    body for an equivalent day."""
    js = JS.read_text()
    assert 'gfbc-unavail">Unavailable:' not in js, "the band panel grew its own content again"
    assert "Bookings on this date still go through" not in js
    # Both branches end at the same renderer.
    assert js.count("this.scopeBlock(") == 2


def test_who_else_is_out_is_still_on_the_grid():
    """Dropping the name list from the panel must not lose the information —
    it is the reason the band calendar exists. One square per member, carrying
    their initials and their name on hover."""
    js = JS.read_text()
    dot = js[js.index('class="gfbc-dot"'):][:300]
    assert "initials(m.name)" in dot
    assert 'title="' in dot, "the squares lost their hover names"


# ── Unavailable marks on the booking calendar ───────────────────────────────

MARKS = ROOT / "app" / "static" / "js" / "artist-availability-marks.js"

def _css_rule(js: str, start_marker: str) -> str:
    """A CSS rule out of the injected style string, bounded by its closing
    brace rather than a character count — comments get added between the
    selector and its declarations, which silently shortens a fixed window."""
    i = js.index(start_marker)
    j = js.index('}"', i)
    return js[i:j]



def test_the_booking_calendar_shows_who_is_unavailable():
    """The band calendar knew who could not play; the calendar an artist
    actually books from did not. You could look straight at an open Saturday
    with half the band away and only find out after applying."""
    assert MARKS.exists()
    html = (ROOT / "app" / "artist-book-gigs.html").read_text()
    assert "artist-availability-marks.js" in html


def test_marks_are_injected_not_built_into_the_render_loop():
    """artist.book-gigs.js is ~127KB and already exposes
    .calendar-day[data-date] as a decoration hook for external-gig bubbles."""
    js = MARKS.read_text()
    assert ".calendar-day[data-date]" in js
    assert "MutationObserver" in js
    # Without the guard the observer sees its own marks and loops.
    assert "if (_injecting) return;" in js


def test_marks_are_cleared_calendar_wide_before_reinjecting():
    """Clearing only the dates in the fresh set strands a mark on a day whose
    last absence was just undone."""
    js = MARKS.read_text()
    fn = js[js.index("function inject()"):][:900]
    assert 'cal.querySelectorAll("." + MARK).forEach' in fn


def test_the_booking_calendar_marks_are_red_for_everyone():
    """On the booking calendar the question is "can we take this gig", so the
    marks use the same red as "cannot play" elsewhere rather than a color per
    member — per-member hues read as decoration, and the darker ones looked
    black at 16px. The band calendar keeps its per-member colors, where
    telling members apart is the point."""
    js = MARKS.read_text()
    assert "hueFor" not in js, "per-member hues are back on the booking calendar"
    rule = _css_rule(js, 'MARK + " b {')
    assert "background:#ef4444" in rule and "color:#fff" in rule
    band = (ROOT / "app" / "static" / "js" / "band-calendar.js").read_text()
    assert "(Number(id) * 47) % 360" in band, "band calendar lost its per-member colors"


def test_a_crowded_day_collapses_to_a_count():
    """Three 16px squares already crowd a cell that may also carry gig
    bubbles."""
    js = MARKS.read_text()
    # `unavail`, not `off`, since 2026-11-18: a row replaced by an
    # other-band chip is not one of the squares being counted.
    assert "unavail.slice(0, 2)" in js and '"+" + (unavail.length - 2)' in js


def test_clearing_a_globally_marked_day_from_a_band_calendar_works():
    """Reported 2026-10-08: a member marked days from his profile, then could
    not un-mark them on the band calendar — "it's not saving".

    A profile day is stored once with artist_id 0 and shows on every band's
    calendar. The toggle only ever created or deleted a band-scoped row, so
    the global one was never touched: the day never cleared, and the first
    click made it MORE unavailable by adding a band row on top."""
    src = ROUTES.read_text()
    fn = _func(src, "_toggle_day")
    assert "_row(0)" in fn, "a band click still ignores the global row"


def test_the_profile_calendar_counts_a_day_off_in_any_scope():
    """The member's own calendar shows every band's marks, so a day held only
    by a band row still reads as off there. Looking for a global row alone
    meant the click on such a day inserted one instead of clearing — marking
    it harder, which is the bug in reverse."""
    src = ROUTES.read_text()
    fn = _func(src, "_toggle_day")
    assert "_any_row() if artist_id == 0" in fn, \
        "the profile calendar is back to checking one scope"


# ── Choosing which bands a day applies to ───────────────────────────────────

def test_a_day_can_be_scoped_to_chosen_bands():
    """A member in several bands saw only "all bands" or an opaque "1 band"
    with no way to change it — the only route to a per-band day was to open
    that band's calendar and click there."""
    src = ROUTES.read_text()
    assert '@router.post("/api/me/days-off/scope")' in src
    js = JS.read_text()
    assert "gfbc-band" in js and "saveScope" in js


def test_the_cell_names_the_band_instead_of_counting_it():
    js = JS.read_text()
    assert '"1 band"' in js
    fn = js[js.index("Personal view. Two independent facts"):][:900]
    assert "off[0].artist_name" in fn


def test_the_scope_control_cannot_trap_the_user():
    """An "All bands" radio was tried first: with it selected the per-band
    boxes were disabled, and a lone radio cannot be unticked, so there was no
    way to narrow the day."""
    js = JS.read_text()
    assert 'name="gfbcScope"' not in js, "the dead-end radio is back"
    # Bounded by the renderer itself, not a character window — the markup moved
    # into a shared function and a fixed window silently stopped covering it.
    blk = js[js.index("Cal.prototype.scopeBlock ="):js.index("Cal.prototype.showDetail =")]
    assert 'type="radio"' not in blk
    # `disabled` is allowed for exactly one reason: a day that has already
    # passed cannot be marked at all, so there is nothing to trap the user
    # into. It must not come back as a mode within an editable day, which is
    # what the radio did — selecting it disabled the boxes and left no way to
    # narrow the day.
    for m in re.finditer(r"disabled", blk):
        ctx = blk[max(0, m.start() - 120):m.start() + 40]
        assert "past" in ctx, f"scope boxes disabled for something other than a past day: {ctx[-90:]}"


def test_every_band_ticked_is_stored_as_all_bands():
    """So it stays right when they later join another band."""
    src = ROUTES.read_text()
    fn = _func(src, "set_day_scope")
    assert "set(ids) == mine" in fn


def test_scoping_rejects_a_band_you_are_not_in():
    src = ROUTES.read_text()
    fn = _func(src, "set_day_scope")
    assert "403" in fn and "not a member" in fn


def test_a_day_you_cannot_play_reads_red():
    js = JS.read_text()
    rule = js[js.index(".gfbc-cell.gfbc-mine {"):][:160]
    assert "239,68,68" in rule, "still amber"


def test_the_instruction_sits_against_the_grid():
    """People start clicking before they read the prose above the card."""
    js = JS.read_text()
    assert "gfbc-banner" in js
    assert "can\\u2019t</b> play" in js or "can’t</b> play" in js
    # Red, matching the color a marked day takes — instruction and result
    # should not say different things.
    rule = js[js.index(".gfbc-banner {"):][:260]
    assert "239,68,68" in rule, "banner is not red"


def test_the_marks_survive_the_calendar_background_reset():
    """artist-book-gigs.html carries a blanket
    `.calendar > * * { background: transparent !important }` — its own comment
    warns it "nukes the background -> invisible text". The chips rendered
    transparent with white text until the rule matched that force."""
    js = MARKS.read_text()
    rule = _css_rule(js, 'MARK + " b {')
    assert "background:#ef4444 !important" in rule


def test_each_mark_says_what_it_means_on_hover():
    """Initials alone do not say what they mean, and hovering the square is
    what someone will try — the row-level title is not reachable that way."""
    js = MARKS.read_text()
    assert "b.title = m.name" in js and "unavailable" in js
    # The "+N" chip names the people it is standing in for.
    assert "more.title = unavail.slice(2)" in js


# ── Telling a multi-band member which bands a click covers ──────────────────

def test_the_band_calendar_states_what_a_click_covers():
    """The two calendars behaved differently with nothing saying so: a click
    here means this band only, a click on the profile means every band. The
    difference was only discoverable by noticing a day had not changed
    somewhere else."""
    js = JS.read_text()
    assert "gfbc-subnote" in js
    # 2026-10-09: both calendars now default to all bands, so the note says
    # that and points at the way to narrow it. Previously they disagreed —
    # band-only here, all-bands on the profile — with nothing saying so.
    assert "all your bands" in js
    # 2026-11-17: "Open a day to limit it to this band" became "untick bands
    # to narrow it", because unticking is now the ONLY way to narrow or clear
    # a day for anyone with two or more bands — a click on a marked day no
    # longer clears it, it opens it. Same job, named after the control that
    # does it.
    assert "untick bands to narrow it" in js
    assert "untick them all to clear it" in js
    # Still only worth saying to someone actually in more than one band —
    # and now said on BOTH calendars, via the one list the scope control
    # itself renders.
    assert "this.scopeBands().length > 1" in js
    assert "myBands || []).length > 1" not in js, (
        "the note is no longer band-mode only")


def test_a_multi_band_member_can_widen_a_day_from_the_band_calendar():
    js = JS.read_text()
    fn = js[js.index('querySelectorAll(".gfbc-band")'):][:600]
    assert "saveScope" in fn
    # The ticked set is sent as the whole answer, so the two calendars cannot
    # disagree about what a scope is.
    assert ".gfbc-band:checked" in fn


def test_the_choice_is_hidden_when_it_cannot_matter():
    """Someone in one band has nothing to choose between, and a derived
    cross-band gig is not theirs to re-scope."""
    js = JS.read_text()
    # One band: the shared renderer says so in words instead of offering a
    # checkbox there is nothing to weigh against.
    blk = js[js.index("Cal.prototype.scopeBlock ="):js.index("Cal.prototype.showDetail =")]
    assert "bands.length < 2" in blk
    assert "Applies to every band you play in" in blk
    # A derived cross-band gig is not theirs to re-scope, and nothing here can
    # clear it.
    band_panel = js[js.index("Identical to the member profile panel"):js.index('var act = "";')]
    assert "meEntry.locked && mineScope === undefined" in band_panel
    assert "committed elsewhere" in band_panel


def test_the_band_calendar_returns_the_viewers_own_bands():
    src = ROUTES.read_text()
    fn = _func(src, "get_band_calendar")
    assert '"my_bands"' in fn and '"artist_id": artist_id' in fn


def test_a_fresh_mark_covers_every_band_wherever_it_was_made():
    """Being unavailable is almost always about the person, not one band. The
    band calendar defaulting to band-only made the same click mean different
    things on two screens."""
    src = ROUTES.read_text()
    fn = _func(src, "toggle_band_day_off")
    assert "mark_scope=0" in fn, "a band click no longer defaults to all bands"
    tog = _func(src, "_toggle_day")
    # mark_scope is separate from artist_id on purpose: artist_id still says
    # which calendar the click came from, and so which band a CLEAR frees up.
    assert "_scope = artist_id if mark_scope is None else mark_scope" in tog


def test_one_click_clears_a_day_however_it_was_marked():
    """Reported 2026-10-04: "I click a day to say unavailable, it defaults all
    bands, good. But I have to click twice to clear."

    Clearing used to convert the global row into band rows for the member's
    OTHER bands, which left the day held by a band row — so it still showed as
    off on the member's own calendar and on the other band's, reading as a
    click that did nothing. A mark covers every band, so a clear does too."""
    src = ROUTES.read_text()
    tog = _func(src, "_toggle_day")
    assert "_other_artist_ids" not in tog, \
        "clearing is demoting to band rows again"
    blk = tog[tog.index("if marked:"):tog.index("return False")]
    assert "_clear_day()" in blk


def test_the_members_own_page_shows_both_halves():
    """Band A's calendar shows its gig; band B's shows the member as out.
    Neither says why. The member's own page is the one screen where both
    meet — "out for Fifty Proof, booked with Fridays Past"."""
    src = ROUTES.read_text()
    fn = _func(src, "get_my_days_off")
    assert '"gigs": gigs' in fn
    assert "gs.status IN" in fn, "bookings are not resolved"
    js = JS.read_text()
    assert "gfbc-gig-tag" in js


def test_an_absence_and_a_booking_can_share_a_day():
    """Two independent facts: an earlier version assigned `dots` twice and the
    second silently won, so a booked day hid the absence or vice versa."""
    js = JS.read_text()
    # Bound by the end of the else-branch, not a character count: comments
    # between the two appends silently shortened a fixed window.
    blk = js[js.index("Personal view. Two independent facts"):]
    blk = blk[:blk.index("cells += ")]
    assert blk.count("dots +=") == 2, "one of them still overwrites"
    assert "dots =" not in blk.replace("dots +=", "")


def test_a_booking_is_not_drawn_as_an_absence():
    """Red means "cannot play". A gig is a different kind of fact."""
    js = JS.read_text()
    rule = _css_rule(js, '".gfbc-gig-tag {')
    assert "239,68,68" not in rule


def test_the_booking_bubble_says_what_it_is():
    """A bare band name sitting next to a red absence marker gave no clue
    which was which."""
    js = JS.read_text()
    assert "<b>BOOKED</b>" in js
    # The label leads, so an ellipsis eats the name and not the word that gives
    # the bubble its meaning.
    tag = js[js.index("<b>BOOKED</b>"):][:200]
    assert tag.index("BOOKED") < tag.index("label")


def test_a_long_band_name_cannot_stretch_the_calendar():
    """A grid item's default min-width is auto, so a long name on the BOOKED
    tag widened its column and stretched the whole grid instead of
    truncating — measured at 241px against a normal 151px cell."""
    js = JS.read_text()
    assert "repeat(7,minmax(0,1fr))" in js
    dots = _css_rule(js, '".gfbc-dots {')
    assert "min-width:0" in dots


def test_the_full_booking_detail_stays_in_the_tooltip():
    """Truncation must not be the only copy of the band name."""
    js = JS.read_text()
    blk = js[js.index("function gigTag("):js.index("function injectStyles(")]
    assert '"Booked with " + g.artist_name' in blk
    assert "venue_name" in blk
    # Every gig on the day, not only the one the badge is labelled with.
    assert "booked.map(" in blk


# ── The toggle as a state machine ───────────────────────────────────────────
#
# Everything above reads the source. That is how this file is built and it is
# cheap, but it is also how the two-click bug survived: every assertion about
# the clear path passed while the path itself left a row behind. These drive
# the real function against a real table instead.

def _toggle_fixture(db):
    """One member in two bands, the shape every scope bug has needed."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (41, 'Dave', 'Drums', 'dave@test.com', 'h')
    """))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state) VALUES
            (51, 41, 'Fridays Past', 'Nashville', 'TN'),
            (52, 41, 'Fifty Proof',  'Nashville', 'TN')
    """))
    db.commit()
    return {"user": 41, "band_a": 51, "band_b": 52}


def _rows(db, user_id, day):
    return sorted(r[0] for r in db.execute(text(
        "SELECT artist_id FROM member_days_off "
        "WHERE user_id = :u AND date(day) = date(:d)"
    ), {"u": user_id, "d": day}).fetchall())


def test_a_band_click_marks_every_band_then_clears_in_one_click(db):
    """The reported bug, end to end. Marking from one band's calendar covers
    both bands; the next click on the same day leaves nothing behind."""
    from backend.routes.availability import _toggle_day
    f = _toggle_fixture(db)
    day = "2027-03-14"

    assert _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0) is True
    assert _rows(db, f["user"], day) == [0], "a fresh mark is not global"

    assert _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0) is False
    assert _rows(db, f["user"], day) == [], \
        "one click did not clear the day — this is the two-click bug"


def test_clearing_is_idempotent_across_repeated_clicks(db):
    """The old code oscillated: clear left a band row, the next mark added a
    global one beside it, and the day could never reach empty again."""
    from backend.routes.availability import _toggle_day
    f = _toggle_fixture(db)
    day = "2027-03-15"
    for _ in range(4):
        assert _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0) is True
        assert _rows(db, f["user"], day) == [0]
        assert _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0) is False
        assert _rows(db, f["user"], day) == []


def test_a_day_is_never_held_by_a_global_row_and_a_band_row_at_once(db):
    """The invariant. Marking "every band" over a day already narrowed to one
    band must absorb it, or clearing needs two clicks again."""
    from backend.routes.availability import _toggle_day
    f = _toggle_fixture(db)
    day = "2027-03-16"
    db.execute(text(
        "INSERT INTO member_days_off (user_id, artist_id, day) "
        "VALUES (:u, :a, :d)"), {"u": f["user"], "a": f["band_b"], "d": day})
    db.commit()

    _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0)
    assert _rows(db, f["user"], day) == [0], "the band row survived the mark"
    _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0)
    assert _rows(db, f["user"], day) == []


def test_the_profile_calendar_clears_a_band_scoped_day_in_one_click(db):
    """A day narrowed to Fifty Proof shows as off on the member's own page, so
    clicking it there has to clear it — not add a global row on top."""
    from backend.routes.availability import _toggle_day
    f = _toggle_fixture(db)
    day = "2027-03-17"
    db.execute(text(
        "INSERT INTO member_days_off (user_id, artist_id, day) "
        "VALUES (:u, :a, :d)"), {"u": f["user"], "a": f["band_b"], "d": day})
    db.commit()

    assert _toggle_day(db, f["user"], 0, day) is False, \
        "the profile calendar marked an already-off day harder"
    assert _rows(db, f["user"], day) == []


def test_a_mixed_day_left_by_the_old_code_clears_in_one_click(db):
    """Production carried days holding both rows, written by the behavior
    this replaces. They have to clear like any other day."""
    from backend.routes.availability import _toggle_day
    f = _toggle_fixture(db)
    day = "2027-03-18"
    for scope in (0, f["band_a"]):
        db.execute(text(
            "INSERT INTO member_days_off (user_id, artist_id, day) "
            "VALUES (:u, :a, :d)"), {"u": f["user"], "a": scope, "d": day})
    db.commit()
    assert _rows(db, f["user"], day) == [0, f["band_a"]]

    assert _toggle_day(db, f["user"], f["band_a"], day, mark_scope=0) is False
    assert _rows(db, f["user"], day) == []


def test_the_booking_bubble_is_centered_in_the_day_square():
    """Measured: left/right 5px and top/bottom 25px inside a 96.6x62 cell.

    The row holding the bubble is a flex item in a column cell with
    align-items:flex-start, so while it stayed in flow it was only as wide and
    tall as its content — justify-content had nothing to center within, and
    `margin:auto` only centered it in the space left under the day number."""
    js = JS.read_text()
    rule = _css_rule(js, '".gfbc-dots-mid {')
    assert "position:absolute" in rule and "inset:0" in rule, \
        "the row is back in flow, so it can only center against its own content"
    assert "justify-content:center" in rule and "align-items:center" in rule
    # Two chips can share a day; without this the pair aligns to the top of
    # the square instead of centring as a group.
    assert "align-content:center" in rule
    # The square is 62px of which the padding is part, so the box has to be
    # measured the same way or the chips sit 7px low.
    assert "box-sizing:border-box" in rule


def test_both_calendars_center_their_cell_content():
    """The band grid kept its squares hard left so they lined up down a
    column; that left the BOOKED badge pinned to a corner, and the two
    calendars laid out the same content differently. Asked for directly."""
    js = JS.read_text()
    assert 'self.o.mode === "band" ? "" : " gfbc-dots-mid"' not in js
    assert js.count('class="gfbc-dots gfbc-dots-mid"') == 1


# ── Scope on the band calendar ──────────────────────────────────────────────

def test_the_optimistic_update_uses_the_scope_the_server_returned():
    """Reported 2026-10-04: "clicking a day on the artist availability page
    still only marks the member out for that artist".

    It did not — the row was written for every band — but `applyLocal` pushed
    a hardcoded `scope: "band"`, so the day panel came up on "just this band"
    immediately after a click that had marked all of them. The UI contradicted
    the row it had just created."""
    js = JS.read_text()
    assert "this.applyLocal(day, j.off, j.scope)" in js, \
        "the toggle response's scope is being thrown away again"
    assert 'scope: "band", is_self: true' not in js, "the scope is hardcoded again"
    assert "scope: scope ||" in js


def test_both_calendars_offer_the_same_per_band_choice():
    """The band panel had two radios — "just this band" / "all of them" — so a
    member in three bands could not pick two, and the control read as a
    different feature from the checkboxes on their profile. Same markup, same
    class, same endpoint."""
    js = JS.read_text()
    assert "gfbcMine" not in js, "the band panel is back on radios"
    # One handler serves both panels; a second would be free to drift.
    assert js.count('querySelectorAll(".gfbc-band")') == 1


def test_the_band_panel_knows_the_viewers_other_bands_rows():
    """The grid only loads THIS band's rows, so ticking boxes from it would
    silently drop a day's rows for the member's other bands. `my_scope` carries
    the viewer's own rows across every band they play in."""
    src = ROUTES.read_text()
    fn = _func(src, "get_band_calendar")
    assert '"my_scope": my_scope' in fn
    # Not filtered to this artist — that is the whole point of it.
    blk = fn[fn.index("my_scope = {}"):fn.index('"my_scope": my_scope')]
    assert "WHERE user_id = :u" in blk and ":aid" not in blk
    js = JS.read_text()
    assert "myScope: j.my_scope" in js


def test_a_band_click_is_not_limited_to_that_band():
    """The endpoint is per-artist but the mark is not, and the docstring said
    otherwise for long enough to be quoted back as the intended behavior."""
    src = ROUTES.read_text()
    fn = _func(src, "toggle_band_day_off")
    assert "mark_scope=0" in fn
    assert "for this band only" not in fn


def test_one_renderer_draws_the_choice_on_both_screens():
    """Asked for twice: "make it look exactly like the members page". It had
    been written out separately on each panel, and the two drifted into reading
    as different features — checkboxes on the profile, a pair of radios on the
    band calendar. A shared function is what makes "the same control" hold."""
    js = JS.read_text()
    assert js.count("Cal.prototype.scopeBlock") == 1
    assert js.count("this.scopeBlock(") == 2, "a panel is drawing its own again"
    # The markup itself lives in exactly one place.
    assert js.count('type="checkbox" class="gfbc-band"') == 1


def test_the_choice_defaults_to_every_band_ticked():
    """A fresh mark covers every band, so that is the state the panel opens
    in — anything else would contradict the row that was just written."""
    js = JS.read_text()
    blk = js[js.index("Cal.prototype.scopeBlock ="):js.index("Cal.prototype.showDetail =")]
    assert "isAll || (pickedIds" in blk


def test_the_band_calendar_shows_its_own_booked_gigs():
    """Asked for 2026-10-04. The band's availability grid knew who could not
    play but not that the band itself was already playing that night."""
    src = ROUTES.read_text()
    fn = _func(src, "get_band_calendar")
    assert '"gigs": gigs' in fn
    js = JS.read_text()
    band = js[js.index('if (this.o.mode === "band") {'):js.index("} else {")]
    assert "gigTag(" in band


def test_the_band_calendar_badge_never_names_another_band():
    """A cross-band commitment reaches this calendar as a bare `locked` with
    no cause — a badge that named the other band's gig would hand over exactly
    what that is there to withhold."""
    src = ROUTES.read_text()
    fn = _func(src, "get_band_calendar")
    blk = fn[fn.index("gigs = {}"):fn.index('.mappings().all():', fn.index("gigs = {}"))]
    # Scoped to this artist on both halves of the UNION — the GigsFill slots
    # and the external gigs — and no artist name is selected at all, which is
    # the surest way not to leak one.
    assert "gs.artist_id = :aid" in blk and "x.artist_id = :aid" in blk
    # The SQL only — the comment above it says the word "artist_name" while
    # explaining why the column is absent.
    sql = blk[blk.index("SELECT date(g.date)"):]
    assert "a.name" not in sql and "artist_name" not in sql
    assert "JOIN artists" not in sql, "another band could join its way in here"


def test_one_builder_draws_the_badge_on_both_calendars():
    """Same lesson as the scope control: two copies drift."""
    js = JS.read_text()
    assert js.count("function gigTag(") == 1
    assert js.count('class="gfbc-gig-tag"') == 1
    assert js.count("gigTag((this.data.gigs") == 2


def test_the_badge_labels_itself_with_whatever_it_was_given():
    """Band name on the member page, where the question is which of their
    bands; venue on the band page, where the band is a given."""
    js = JS.read_text()
    blk = js[js.index("function gigTag("):js.index("function injectStyles(")]
    assert "booked[0].artist_name || booked[0].venue_name" in blk


def test_member_squares_sit_in_the_corner_the_booking_calendar_uses():
    """Centring the badge had dragged the member squares off the corner with
    it, because both shared one flex row. They are separate layers now: the
    squares in the bottom-left, the same place, offsets and size the booking
    calendar puts them, so one member is one mark across the app."""
    js = JS.read_text()
    rule = _css_rule(js, '".gfbc-marks {')
    assert "position:absolute" in rule and "left:4px" in rule and "bottom:3px" in rule
    marks_js = MARKS.read_text()
    booking = _css_rule(marks_js, 'MARK + " { position:absolute;')
    for prop in ("left:4px", "bottom:3px"):
        assert prop in booking, "the booking calendar moved; these must stay matched"
    # Above the centered layer, or the per-member hover titles are unreachable.
    assert "z-index:3" in rule
    assert "z-index:1" in _css_rule(js, '".gfbc-dots-mid {')


def test_the_badge_and_the_squares_are_not_in_the_same_row():
    js = JS.read_text()
    assert 'class="gfbc-marks"' in js
    band = js[js.index('if (this.o.mode === "band") {'):js.index("} else {")]
    assert "marks =" in band and "dots = gigTag(" in band


# ── Past days ──────────────────────────────────────────────────────────────

def test_a_past_day_cannot_be_marked(db):
    """Reported 2026-10-05: the grid let you mark days that had already gone.
    Nothing reads them — every availability query filters `>= today` — so the
    click wrote a row that would never be seen by a bandmate, a booking
    warning or an email."""
    from backend.routes.availability import (_toggle_day, set_weekday_occurrences,
                                             list_weekday_occurrences, set_day_scope)
    from fastapi import HTTPException
    import datetime

    f = _toggle_fixture(db)
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

    for call, what in (
        (lambda: _toggle_day(db, f["user"], f["band_a"], yesterday, mark_scope=0), "toggle"),
        (lambda: set_weekday_occurrences({"day": yesterday, "dates": [yesterday]},
                                         user=type("U", (), {"id": f["user"]})(), db=db), "weekday set"),
        (lambda: list_weekday_occurrences(yesterday,
                                          user=type("U", (), {"id": f["user"]})(), db=db), "weekday list"),
        (lambda: set_day_scope({"day": yesterday, "bands": "all"},
                               user=type("U", (), {"id": f["user"]})(), db=db), "scope"),
    ):
        try:
            call()
            raise AssertionError(f"{what} accepted a past day")
        except HTTPException as e:
            assert e.status_code == 400

    assert _rows(db, f["user"], yesterday) == [], "a past day was written anyway"


def test_today_is_still_markable(db):
    """The boundary is "has passed", not "is not in the future" — someone
    marking themselves out this morning for tonight is the normal case."""
    from backend.routes.availability import _toggle_day
    import datetime
    f = _toggle_fixture(db)
    today = datetime.date.today().isoformat()
    assert _toggle_day(db, f["user"], f["band_a"], today, mark_scope=0) is True
    assert _rows(db, f["user"], today) == [0]


def test_the_grid_refuses_a_past_cell_before_asking_the_server():
    """The endpoint is the rule, but a click that silently did nothing would
    read as the calendar being broken."""
    js = JS.read_text()
    blk = js[js.index("if (Date.now() - (self._lpAt || 0) < 700) return;"):][:700]
    assert "< iso(new Date())" in blk
    assert "That day has passed." in blk
    # Still selectable — a past night's line-up is worth reading.
    assert "showDetail" in blk


def test_a_square_means_availability_not_a_busy_band():
    """2026-11-18, the owner: *"the JC is availability, and is only there when
    JC is unavailable"* -- so a mark whose only cause is a booking with a band
    the VIEWER controls is replaced, for that viewer, by that band's name.

    The server's half: rows say where they came from (`marked`), and name the
    band only on the viewer's own row and only for bands they play in."""
    src = ROUTES.read_text()
    fn = src[src.index("def get_artist_calendar"):] if "def get_artist_calendar" in src \
        else src[src.index("# BAND CALENDAR (2026-10-04)"):]
    fn = fn[:fn.index('return {\n        "days"')]
    assert '"marked": True,' in fn, "a clicked day says so"
    assert '"marked": False,' in fn, "and a derived one says so too"
    assert "_my_band_names" in fn
    assert 'p.get("with_artist") in _my_band_names' in fn, (
        "a band the viewer does not play in is never named")
    assert "_mine and p.get" in fn


def test_the_chip_runs_against_a_real_dom():
    """tests/js/other_band_chip_dom.js drives the real calendar: the chip
    replacing the square, the square surviving when the day was ALSO marked
    off, and another member's square keeping its silence."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/other_band_chip_dom.js"],
                         capture_output=True, text=True, timeout=120,
                         cwd=str(ROUTES.parent.parent.parent))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_chip_cannot_be_mistaken_for_this_bands_booking():
    """A solid badge on Fifty Proof's calendar would read, at a glance, as
    Fifty Proof being booked. The chip is an outline."""
    js = JS.read_text()
    style = js[js.index(".gfbc-otherband {"):]
    style = style[:style.index("}")]
    assert "border:1px solid" in style
    assert "background" not in style, "no fill: it is not a badge"
    chip = js[js.index("mineBooked.forEach"):]
    chip = chip[:chip.index("});")]
    assert "gfbc-otherband" in chip
    assert "gfbc-gig-tag" not in chip


def test_the_booking_grid_follows_the_same_rule():
    """2026-11-18, the owner: *"i'm on fifty proof calendar and today, i see
    the JC, shouldn't i see the fridays past marker we just added instead?"*
    He was on the BOOKING grid, which draws its own red squares from the same
    payload (`artist-availability-marks.js`) and had the same confusion. One
    rule, two calendars."""
    js = (ROUTES.parent.parent.parent
          / "app/static/js/artist-availability-marks.js").read_text()
    assert "m.is_self && m.locked && !m.marked && m.with_artist" in js, (
        "the same test as the band calendar, word for word")
    assert "unavail.slice(0, 2)" in js, (
        "the squares are what is LEFT after the replaced rows come out")
    assert "if (!wrap.childNodes.length) return;" in js, (
        "and a day whose only row became a chip must not leave an empty mark")
    # The row's own tooltip may only describe the squares it still has.
    row = js[js.index("var names = unavail.map"):]
    row = row[:row.index("// Two initials")]
    assert "unavail.length === 1" in row and "off.length" not in row
