"""A pick the venue made is visible to the venue that made it.

2026-11-21, the owner: *"venue calendar, when user picks artist, the gig
bubble should change color and show the artist name instead of Open"*.

Phase 1's rule is that nothing reaches the ARTIST until Finalize, and that
stands. What it was never meant to mean is that the pick is invisible to the
venue: the only surface showing one was the gig's own modal, so a venue
scanning the month saw a calendar of OPEN nights it had already decided.

`list_venue_gigs` now carries the picked act on each slot. The bubble's own
state machine is in `tests/js/venue_picked_bubble_dom.js`; what is checked
here is the payload it reads, and above all the rows that must NOT appear in
it -- a finalized pick is a booking and the slot's own status paints that,
and a pick belonging to another venue's gig must never leak in.
"""
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm
from backend.services import venue_lineup as vl


def _user(uid):
    return types.SimpleNamespace(id=uid)


def _soon(days=60):
    import datetime as _dt
    return (_dt.date.today() + _dt.timedelta(days=days)).isoformat()


@pytest.fixture
def picked(db, seed_entities):
    """Venue 20 books its own line-up; a two-slot night; two acts available.

    The date is ~60 days out rather than 2099: `get_venue_availability`
    windows at `days=400` from the venue's own today, so a far-future
    fixture date returns an EMPTY board and every assertion about the feed
    would have been vacuous. Still comfortably future for the past-date
    gates the pick tests rely on.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (7, 'Pat', 'Picked', 'pat@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles, repertoire)
        VALUES (12, 7, 'Test Artist New', 'Nashville', 'TN', 'Live Band',
                'Solo,Duo,Trio,Full Band', 'Country,Pop,Rock', 'Covers')"""))
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books', "
                    "timezone = 'America/Chicago' WHERE id = 20"))
    db.execute(text("""
        UPDATE artists SET artist_type = 'Live Band',
                           band_formats = 'Full Band', styles = 'Rock'
         WHERE id = 10"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (980, 20, :d, '19:00', '23:00', 300, 'open', 1,
                'Live Band', 0)"""), {"d": _soon()})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9801, 980, 1, '19:00', '21:00', 150, 'open', 'Live Band'),
               (9802, 980, 2, '21:00', '23:00', 150, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (990, 980, 12, :src, 0),
               (991, 980, 10, :src, 0)"""), {"src": bm.SOURCE_AVAILABILITY})
    db.commit()
    return {"venue": 20, "gig": 980, "slot1": 9801, "slot2": 9802,
            "act": 12, "other": 10}


def _slots(db, venue_id, gig_id, as_user=2):
    from backend.routes.gigs import list_venue_gigs
    rows = list_venue_gigs(venue_id, user=_user(as_user), db=db)
    gig = next((g for g in rows if g["id"] == gig_id), None)
    assert gig is not None, "gig %s missing from the venue's calendar" % gig_id
    return {s["slot_id"]: s for s in (gig["slots"] or [])}


def test_nothing_picked_means_no_name_on_any_slot(db, picked):
    """The control. A payload that always carried a name would satisfy every
    assertion below while painting the whole calendar purple."""
    slots = _slots(db, picked["venue"], picked["gig"])
    assert len(slots) == 2, sorted(slots)
    for sid, s in slots.items():
        assert not s["picked_artist_name"], (sid, s["picked_artist_name"])
        assert not s["picked_artist_id"], (sid, s["picked_artist_id"])


def test_a_pick_puts_the_act_on_its_own_slot(db, picked):
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()

    slots = _slots(db, picked["venue"], picked["gig"])
    assert slots[picked["slot2"]]["picked_artist_name"] == "Test Artist New"
    assert slots[picked["slot2"]]["picked_artist_id"] == picked["act"]
    # And ONLY that slot: the bubbles are per slot, and a name bleeding onto
    # the sibling would tell the venue it had filled a night it had not.
    assert not slots[picked["slot1"]]["picked_artist_name"], (
        "the pick leaked onto the other slot")


def test_unpicking_takes_the_name_back_off(db, picked):
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    vl.unpick(db, picked["venue"], picked["gig"], picked["act"])
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"], (
        "the bubble would still name an act the venue has un-picked")


def test_a_finalized_pick_is_not_reported_as_picked(db, picked):
    """By then it is a booking -- there is an offer out and the slot's own
    status is what should paint the bubble. Reporting it as a pick would
    paint the night violet ("pencilled in, nothing sent") when an offer is
    sitting in the act's inbox.
    """
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    # `finalize` sets BOTH -- `finalized_at` and `source='hold'`. Asserted
    # one at a time, because together either filter alone would carry the
    # test and the other could be deleted unnoticed: removing
    # `finalized_at IS NULL` from the query left this green when it was
    # written as one step.
    db.execute(text("""UPDATE gig_waitlist SET finalized_at = '2099-01-01 00:00:00'
                        WHERE id = 990"""))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"], (
        "finalized_at alone no longer excludes the row")

    db.execute(text("""UPDATE gig_waitlist SET finalized_at = NULL,
                                               source = 'hold'
                        WHERE id = 990"""))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"], (
        "a 'hold' row is still being reported as a pencilled-in pick")


def test_a_withdrawn_act_is_not_reported_as_picked(db, picked):
    """`withdraw_availability` deletes the row. Nothing should survive it --
    the venue is told in-app, and the bubble must agree with that message."""
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    db.execute(text("DELETE FROM gig_waitlist WHERE id = 990"))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"]


def test_a_deleted_artist_is_not_named(db, picked):
    """`deleted_at` is the tombstone this repo has been bitten by before --
    `flyers.py` kept its own access gate missing exactly this clause."""
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    db.execute(text("UPDATE artists SET deleted_at = '2099-01-01' WHERE id = 12"))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"]


def test_two_picks_on_one_night_each_name_their_own_slot(db, picked):
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    vl.pick(db, picked["venue"], picked["gig"], picked["other"],
            slot_id=picked["slot1"])
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert slots[picked["slot2"]]["picked_artist_name"] == "Test Artist New"
    assert slots[picked["slot1"]]["picked_artist_name"] == "Alice Band"


def test_another_venues_pick_never_appears(db, picked, seed_entities):
    """`picked_slot_id` is global, so the subquery is joined on the SLOT and
    the slot belongs to one gig. Pinned because the correlated subquery has
    no venue clause of its own and reads as if it might need one."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (981, 21, :d, '19:00', '23:00', 300, 'open', 1,
                'Live Band', 0)"""), {"d": _soon()})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9811, 981, 1, '19:00', '23:00', 300, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  picked_at, picked_slot_id)
        VALUES (992, 981, 12, :src, 0, '2099-01-01 00:00:00', 9811)"""),
        {"src": bm.SOURCE_AVAILABILITY})
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    for sid, s in slots.items():
        assert not s["picked_artist_name"], (
            "another venue's pick showed on slot %s" % sid)


# ── comma spacing, which the owner has now asked for twice ────────────────
# 2026-11-21: *"we did this before, remember to add a space after commas when
# listing lineup etc"*. `window.gfCsvText` (gig-lineup-text.js) was built the
# first time he asked, about genres -- and applied at ONE call site. These
# are the surfaces that print the stored string, which the multi-selects join
# with bare commas ("Solo,Duo,Trio,Full Band").

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "app", "static", "js")

# (file, the function or region that renders the axes)
#
# 2026-11-22: `gf-lineup-row.js` is the list here now, and the two surfaces
# that used to spell their own axes line DELEGATE to it -- the owner asked
# for the gig bubble's modal and the Line-up tab to function the same, and
# they had drifted (the tab's version dropped Tribute's companion name, so
# one act read two ways). So the speller is asserted at the one definition,
# and the two callers are asserted to still go through it; see
# `test_both_surfaces_delegate_the_axes_line`.
CSV_SURFACES = [
    ("gf-lineup-row.js", "function axes"),
    ("admin-directory.js", "band_formats', 'Lineup'"),
]


# A field reaching an escaper with NOTHING between it and the closing paren
# is the defect: the stored string goes straight to the reader. The lookahead
# for a following `.` is what tells that apart from the several places that
# legitimately `.split(',')...join(', ')` or `.replace(/,/g, ', ')` on the way
# -- the first draft of this check flagged all six of those and no real ones.
_RAW_RENDER = re.compile(
    r"_?esc\(\s*[A-Za-z_$][\w$]*\.(band_formats|styles|repertoire)\b(?!\s*\.)")


@pytest.mark.parametrize("fname,anchor", CSV_SURFACES)
def test_the_axes_are_spaced_wherever_they_are_listed(fname, anchor):
    src = open(os.path.join(JS, fname), encoding="utf-8").read()
    at = src.find(anchor)
    assert at != -1, "%s no longer contains %r" % (fname, anchor)
    region = src[at:at + 3200]
    bad = ["%s: %s" % (fname, m.group(0)) for m in _RAW_RENDER.finditer(region)]
    assert not bad, (
        "these print the stored comma string straight into HTML: %s" % bad)
    # File-wide: two of the three reach the speller through a short local
    # wrapper declared well above the render (`_csv`, `_csvText`), which a
    # window around the anchor does not see.
    assert "gfCsvText" in src, (
        "%s renders the axes without going through window.gfCsvText" % fname)


def test_no_surface_anywhere_prints_the_axes_unspaced():
    """Repo-wide, because the owner has now asked for this twice and the
    first fix went in at a single call site.

    Note what this does NOT require: one speller. Four other files
    (`venue.create-gigs.js`, `artist.book-gigs.js`, `artist-profile-init.js`,
    `public-gigs.js`) hand-roll the spacing with their own split/join or
    replace. They are all CORRECT, so converting them would be churn with
    nothing visible behind it -- and two of their pages do not load
    `gig-lineup-text.js`. The rule enforced here is the one the reader cares
    about: nothing reaches them unspaced.
    """
    offenders = []
    for name in sorted(os.listdir(JS)):
        if not name.endswith(".js"):
            continue
        src = open(os.path.join(JS, name), encoding="utf-8").read()
        for m in _RAW_RENDER.finditer(src):
            offenders.append("%s:%d  %s"
                             % (name, src[:m.start()].count("\n") + 1, m.group(0)))
    assert not offenders, (
        "the multi-selects store these joined with bare commas, so this "
        "reads as \"Solo,Duo,Trio\":\n  " + "\n  ".join(offenders))


def test_this_check_can_still_see_the_defect_it_was_written_for():
    """Guarding the guard: the lookahead that removed six false positives
    must not have removed the true positive with them."""
    assert _RAW_RENDER.search("${_esc(r.band_formats)}"), "blind to the real shape"
    assert _RAW_RENDER.search("esc(r.styles || '-')"), "blind to a defaulted one"
    assert not _RAW_RENDER.search("esc(a.styles.split(',').join(', '))"), (
        "still flagging a correctly-spaced render")
    assert not _RAW_RENDER.search("esc(artist.band_formats.replace(/,/g, ', '))"), (
        "still flagging the replace() spelling")


def _fn_body(src, name):
    """One function, sliced to its own braces.

    A fixed-size window from the declaration is the obvious thing and it
    breaks silently: it was `src[at:at + 6000]` here, and adding seven
    lines of comment ABOVE the line being checked pushed that line out of
    the window, so the test failed claiming the code had been removed. The
    same slice could just as easily have grown to include the NEXT
    function and gone on passing on its strings. Brace-matching has
    neither failure.
    """
    at = src.index("function %s(" % name)
    if src[at - 6:at] == "async ":
        at -= 6
    i, depth = src.index("{", at), 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[at:j + 1]
    raise AssertionError("unbalanced braces in %s" % name)


def test_the_shared_speller_spaces_all_three_list_fields():
    """The repo-wide regex cannot see this one: the axes go into an ARRAY
    and are escaped later as one joined string, so there is no
    `esc(r.styles)` to match. Reverting it to the raw fields left the sweep
    green, which is exactly the shape of bug the sweep exists to catch.

    Driven, not grepped (2026-11-22). This used to read `gig-modal.js`'s
    own `const bits = [...]` expression, which no longer exists -- both
    surfaces now call `gfLineupRow.axes`. A source check at the new home
    would be the same brittle shape one level down, so the function is
    RUN instead, which settles the question for every caller at once.
    """
    import subprocess
    src = os.path.join(JS, "gf-lineup-row.js")
    script = (
        "const fs=require('fs');"
        "global.window={};"
        "eval(fs.readFileSync(%r,'utf8'));"
        "const a={artist_type:'Live Band',band_formats:'Solo,Duo,Trio',"
        "repertoire:'Covers,Tribute',tribute_to:'Petty',"
        "styles:'Rock,Pop,Country'};"
        "process.stdout.write(window.gfLineupRow.axes(a));" % src
    )
    out = subprocess.run(["node", "-e", script], cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    line = out.stdout
    # Every comma followed by a space, in all three multi-selects.
    assert ",S" not in line and ",P" not in line and ",T" not in line, line
    assert "Solo, Duo, Trio" in line, line
    assert "Rock, Pop, Country" in line, line
    # And the Tribute companion name, which the Line-up tab's own copy of
    # this line dropped -- the drift that prompted the one definition.
    assert "Tribute (Petty)" in line, line


def test_both_surfaces_delegate_the_axes_line():
    """Neither surface may go back to spelling its own.

    `gf-lineup-row.js` is where the rule lives; what this pins is that the
    two files which used to have their own copies still ask for it. The
    behavioral half -- that the two render one act identically -- is
    `tests/js/the_two_surfaces_function_the_same.js`.
    """
    # Scoped to the functions that render an ACT's row. A file-wide ban on
    # `gfCsvText` was the first draft and was wrong: `gig-modal.js` also
    # prints the GIG's own lineup (`data.band_formats`) and reaches the
    # speller directly for it, which is correct -- a gig is not an act and
    # has no artist_type, repertoire or tribute name to order.
    regions = [("gig-modal.js", "_availabilityRoster"),
               ("gig-modal.js", "_awaitingBlock"),
               ("venue-lineup.js", "_actRow"),
               ("venue-lineup.js", "_chaseRow")]
    for fname, fn in regions:
        src = open(os.path.join(JS, fname), encoding="utf-8").read()
        body = _fn_body(src, fn)
        code = re.sub(r"/\*[\s\S]*?\*/", " ", body)
        code = re.sub(r"(^|[^:])//[^\n]*", r"\1 ", code)
        assert re.search(r"(axes\(|_axes\()", code), (
            "%s:%s no longer routes its axes line through the shared "
            "speller" % (fname, fn))
        assert "gfCsvText" not in code, (
            "%s:%s spells its own commas again -- the point of the shared "
            "`axes` is that the ORDER and the Tribute name come with the "
            "spacing" % (fname, fn))


def test_every_page_that_needs_the_speller_loads_it():
    app = os.path.join(ROOT, "app")
    # `gf-lineup-row.js` joins the list: it is the speller's caller for the
    # two surfaces now, and it falls back to a local spacing if
    # `gfCsvText` is absent -- which reads correct and is not the shared
    # one, so the page must still carry it.
    needs = {"gig-modal.js", "venue-lineup.js", "admin-directory.js",
             "gf-lineup-row.js"}
    missing = []
    for page in sorted(os.listdir(app)):
        if not page.endswith(".html"):
            continue
        txt = open(os.path.join(app, page), encoding="utf-8").read()
        if not any(n in txt for n in needs):
            continue
        if "gig-lineup-text.js" not in txt:
            missing.append(page)
    assert not missing, (
        "these render the axes with no gfCsvText on the page, so the guard "
        "falls back and the commas go unspaced: %s" % missing)


def test_the_bubble_state_machine_under_node():
    """Drives tests/js/venue_picked_bubble_dom.js, which slices the real
    `slotPickState` out of venue.create-gigs.js.

    It covers the states that must BEAT a pick -- booked, draft, cancelled,
    started, pending contract, pending approval -- which is where this would
    go wrong in a way nobody notices until a venue reads a violet bubble on
    a night that is actually sold.
    """
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "venue_picked_bubble_dom.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ── the Line-up tab needs the slots to offer a dropdown ───────────────────
# 2026-11-21, the owner: *"clicking pick button, user needs which slot
# option...just add the same slot pulldown we use on the gig modal now, keep
# it consistent"*.
#
# `GET /api/venues/{id}/availability` carried no slot information, so the tab
# POSTed a pick with no `slot_id`, caught the 409 `vl.pick` answers with, and
# tried to ask from the error. That could never work: `apiPostSafe` throws
# `new Error(message)` and discards the structured `detail`, so the `slots`
# array never reached the page and the refusal read as a dead end.

def test_the_availability_feed_names_the_slots_each_act_can_play(db, picked):
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    gig = next(g for g in out["gigs"] if g["gig_id"] == picked["gig"])
    acts = {a["artist_id"]: a for a in gig["available"]}
    assert set(acts) == {picked["act"], picked["other"]}, sorted(acts)
    for aid, a in acts.items():
        got = [s["slot_id"] for s in a["matching_slots"]]
        assert sorted(got) == [picked["slot1"], picked["slot2"]], (aid, got)
        # The dropdown prints the number and the time, so both must travel.
        for s in a["matching_slots"]:
            assert s["slot_number"] in (1, 2), s
            assert s["start_time"], s


def test_a_filled_slot_drops_out_of_the_choices(db, picked):
    """The dropdown must not offer a slot the server would refuse. Driven
    through a real booking rather than by editing the status, so the
    matcher's own definition of "open" is the one under test."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = 10
                        WHERE id = :s"""), {"s": picked["slot1"]})
    db.commit()
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    gig = next(g for g in out["gigs"] if g["gig_id"] == picked["gig"])
    for a in gig["available"]:
        got = [s["slot_id"] for s in a["matching_slots"]]
        assert got == [picked["slot2"]], (a["artist_id"], got)


def test_the_two_screens_cannot_disagree_about_the_slots(db, picked):
    """The Line-up tab's dropdown and the gig modal's must offer the same
    slots -- they are the same decision. One matcher, asserted against each
    other rather than trusted to stay in step."""
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    gig = next(g for g in out["gigs"] if g["gig_id"] == picked["gig"])
    tab = {a["artist_id"]: sorted(s["slot_id"] for s in a["matching_slots"])
           for a in gig["available"]}

    modal = {r["artist_id"]: sorted(s["slot_id"] for s in r["matching_slots"])
             for r in vl.roster_for_gig(db, picked["gig"])}
    assert tab == modal, ("the Line-up tab and the gig modal disagree: "
                          "%s vs %s" % (tab, modal))


def test_a_broken_matcher_does_not_empty_the_board(db, picked, monkeypatch):
    """A venue reading an empty board concludes nobody is available. The row
    renders without a dropdown instead, and `vl.pick` still refuses an
    impossible slot."""
    import backend.services.venue_lineup as _vlmod
    monkeypatch.setattr(_vlmod, "_open_slots_matching",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    gig = next(g for g in out["gigs"] if g["gig_id"] == picked["gig"])
    assert len(gig["available"]) == 2, gig["available"]
    assert all(a["matching_slots"] == [] for a in gig["available"])


def test_the_lineup_tab_under_node():
    """Drives tests/js/venue_lineup_dom.js, which runs the real module in
    jsdom. It covers the dropdown, the single-slot shortcut, that the POST
    carries what the venue CHOSE rather than the first option, and that
    nothing reaches `window.prompt` any more.
    """
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "venue_lineup_dom.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_finalize_and_pick_share_one_spacing():
    """2026-11-21, the owner: *"Finalize Calendar button, make it have same
    spacing as Pick button."*

    Finalize carried no padding of its own and took whatever `.btn-primary`
    gave it, while every row button set `5px 12px`. Declared once as `BTN`
    rather than typed at each button -- the gig modal reached SIX different
    inline paddings that way, and this file now has five buttons.
    """
    src = open(os.path.join(JS, "venue-lineup.js"), encoding="utf-8").read()
    m = re.search(r"var BTN = '([^']*)'", src)
    assert m, "venue-lineup.js no longer declares one button spacing"
    assert "padding:" in m.group(1) and "font-size:" in m.group(1), m.group(1)

    # Every button on the screen uses it, with ONE named exception: the gig
    # header is a transparent full-width disclosure with `padding:0`, not a
    # pill, and giving it a pill's padding would push the date off the row.
    # Everything else -- Pick, Un-pick, Already booked, Finalize, Show More
    # -- is counted, so adding a sixth without BTN fails here rather than
    # looking very slightly wrong on screen.
    buttons = re.findall(r"<button type=\"button\"(?:[^>]|\n)*?>", src)
    assert len(buttons) >= 5, "%d buttons found" % len(buttons)
    # Named exceptions, each a control that is deliberately NOT a pill:
    #   lineup-gig-toggle   the night's full-width disclosure header; a
    #                       pill's padding would push the date off the row.
    #   lineup-find-artists  text links out of the chase list (2026-11-22),
    #   lineup-manage-roster `background:transparent;border:0;padding:0`.
    #                       Giving them BTN would make them read as two
    #                       more buttons competing with Ask and Offer
    #                       Slot, which are the actions on that panel.
    #   vl-draft-row        a full-width date line in the unpublished
    #                       strip (2026-12-03), the same shape as the
    #                       gig header above and for the same reason: a
    #                       pill's padding would push the date off the
    #                       row. Its SIBLING `vl-draft-pub` is a real
    #                       pill and does use BTN, which is the
    #                       distinction -- the row is a disclosure, the
    #                       button beside it is an action.
    _NOT_PILLS = ("lineup-gig-toggle", "lineup-find-artists",
                  "lineup-manage-roster", "vl-draft-row")
    bad = [b[:100] for b in buttons
           if "BTN" not in b and not any(c in b for c in _NOT_PILLS)]
    assert not bad, ("these set their own spacing instead of BTN:\n  "
                     + "\n  ".join(bad))

    # And nothing re-types the literal, which is how they drift.
    assert src.count("padding:5px 12px") == 1, (
        "the spacing is written out more than once: %d times"
        % src.count("padding:5px 12px"))


# ── every upcoming night is on the board ──────────────────────────────────
# 2026-11-21, the owner: *"lineup tab, all gigs should show here even if no
# artists have marked available"*. The feed INNER JOINed the availability
# rows, so a night nobody had answered did not exist on the one screen the
# venue plans the month on -- and "nobody is free that Friday" could not be
# told apart from "I never posted that Friday".

def test_a_night_nobody_answered_is_still_on_the_board(db, picked):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (982, 20, :d, '19:00', '23:00', 250, 'open', 1,
                'Live Band', 0)"""), {"d": _soon(70)})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9821, 982, 1, '19:00', '23:00', 250, 'open', 'Live Band')"""))
    db.commit()

    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    ids = [g["gig_id"] for g in out["gigs"]]
    assert 982 in ids, (
        "a gig with no availability is missing from the board: %s" % ids)
    quiet = next(g for g in out["gigs"] if g["gig_id"] == 982)
    assert quiet["available"] == [], quiet["available"]
    # It must still carry what the card renders.
    assert quiet["open_slots"] == 1, quiet["open_slots"]
    assert quiet["date"] and quiet["start_time"], quiet
    # And the answered night is unharmed.
    busy = next(g for g in out["gigs"] if g["gig_id"] == picked["gig"])
    assert len(busy["available"]) == 2, busy["available"]


def test_a_silent_night_does_not_inflate_the_artist_count(db, picked):
    """The LEFT JOIN emits one NULL-artist row per empty night. Counting
    those would tell a venue with ten silent dates that acts are available."""
    from backend.routes.waitlist import get_venue_availability
    before = get_venue_availability(picked["venue"], user=_user(2),
                                    db=db)["artist_count"]
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (983, 20, :d, '19:00', '23:00', 250, 'open', 1,
                'Live Band', 0)"""), {"d": _soon(75)})
    db.commit()
    after = get_venue_availability(picked["venue"], user=_user(2),
                                   db=db)["artist_count"]
    assert after == before, (
        "an empty night changed the artist count: %s -> %s" % (before, after))


def test_a_declined_act_does_not_take_its_night_with_it(db, picked):
    """The act's own filters had to move INTO the join condition. Left in the
    WHERE they would drop the whole GIG -- the clause meant to drop one act
    taking the night with it, which is the shape of bug this join creates.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (984, 20, :d, '19:00', '23:00', 250, 'open', 1,
                'Live Band', 0)"""), {"d": _soon(80)})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9841, 984, 1, '19:00', '23:00', 250, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  offer_declined)
        VALUES (995, 984, 12, :src, 0, 1)"""),
        {"src": bm.SOURCE_AVAILABILITY})
    db.commit()
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    gig = next((g for g in out["gigs"] if g["gig_id"] == 984), None)
    assert gig is not None, (
        "the night vanished because its only act had declined")
    assert gig["available"] == [], gig["available"]


def test_a_tombstoned_act_does_not_take_its_night_with_it(db, picked):
    """Same trap, the other filter."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (985, 20, :d, '19:00', '23:00', 250, 'open', 1,
                'Live Band', 0)"""), {"d": _soon(85)})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9851, 985, 1, '19:00', '23:00', 250, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, deleted_at)
        VALUES (99, NULL, 'Gone Act', 'Nashville', 'TN', '2026-01-01')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (996, 985, 99, :src, 0)"""), {"src": bm.SOURCE_AVAILABILITY})
    db.commit()
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    gig = next((g for g in out["gigs"] if g["gig_id"] == 985), None)
    assert gig is not None, (
        "the night vanished because its only act was tombstoned")
    assert gig["available"] == [], gig["available"]


def test_a_cancelled_night_is_still_off_the_board(db, picked):
    """Widening the join must not widen the WHERE. A cancelled date has
    nothing to pick for."""
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": picked["gig"]})
    db.commit()
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    assert picked["gig"] not in {g["gig_id"] for g in out["gigs"]}


def test_a_past_night_is_still_off_the_board(db, picked):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (986, 20, :d, '19:00', '23:00', 250, 'open', 1,
                'Live Band', 0)"""), {"d": _soon(-10)})
    db.commit()
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    assert 986 not in {g["gig_id"] for g in out["gigs"]}


def test_another_venues_night_is_not_on_this_board(db, picked):
    """The join widened; the venue filter did not."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (987, 21, :d, '19:00', '23:00', 250, 'open', 1,
                'Live Band', 0)"""), {"d": _soon(90)})
    db.commit()
    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(picked["venue"], user=_user(2), db=db)
    assert 987 not in {g["gig_id"] for g in out["gigs"]}


# ── one booked slot must not take the panel from the others ─────────────
#
# 2026-11-22, the owner: *"on the calendar, if user clicks on the slot that
# is selected with an artist, the modal doesn't show this info at the
# top...they both should show it, they are the same gig, with 2 separate
# slots."*
#
# `openGigModal`'s open-gig branch checks `_hasBookedSlot` and hands a
# multi-slot gig off to `_showBookedGigModal` the moment ONE slot is booked.
# The open branch mounts the availability roster; the booked one never did.
# So booking the first act removed Pick, Unpick, Ask and Offer Slot for the
# whole night -- including the slots still waiting to be filled, which is
# exactly when a hand-booking venue needs them.
#
# Source-level, and deliberately so: driving this view in jsdom means
# standing up a 252KB module, a modal skeleton and a dozen fetches, and the
# thing that broke is one missing call. What these pin is that the call is
# there, that it is the SAME renderer as the other call site, and that it
# runs before the view returns.

def _vcg():
    return open(os.path.join(JS, "venue.create-gigs.js"), encoding="utf-8").read()


def test_both_modal_paths_mount_the_availability_panel():
    src = _vcg()
    mounts = src.count("window._gmMountVenueRoster(")
    assert mounts >= 2, (
        "only %d call site(s) to _gmMountVenueRoster -- the booked-slot "
        "view and the open-gig view each need one, or booking the first "
        "act strips the line-up controls off the rest of the night" % mounts)


def test_the_booked_view_mounts_it():
    """Scoped to that function, so a second call site elsewhere cannot
    satisfy the count above while this view still goes without."""
    src = _vcg()
    at = src.index("async function _showBookedGigModal(")
    # To the next top-level `async function` / `function` at column 0.
    nxt = re.search(r"\n(?:async )?function ", src[at + 10:])
    body = src[at:at + 10 + (nxt.start() if nxt else len(src))]
    assert "window._gmMountVenueRoster(" in body, (
        "_showBookedGigModal does not mount the availability roster, so a "
        "multi-slot gig loses Pick/Unpick/Ask/Offer Slot as soon as one "
        "slot is booked")
    assert "venue-gig-roster" in body, body[:200]
    # And it clears any panel from a previous open first -- the modal is
    # reused, so without this the venue sees the last gig's roster.
    assert body.index("getElementById('venue-gig-roster')") \
        < body.index("window._gmMountVenueRoster("), (
        "the stale panel is not removed before the new one is mounted")


def test_neither_path_decides_for_itself_whether_to_show_it():
    """`_gmMountVenueRoster` asks the server whether the venue hand-books
    and renders nothing when it does not. A second rule at either call
    site is how the two views come to disagree about when the panel
    belongs."""
    src = _vcg()
    for marker in ("venue_books", "booking_mode"):
        near = [m.start() for m in re.finditer(re.escape(marker), src)]
        for pos in near:
            window = src[max(0, pos - 400):pos + 400]
            assert "window._gmMountVenueRoster(" not in window, (
                "a %r check sits beside a roster mount -- the decision "
                "belongs to _gmMountVenueRoster alone" % marker)
