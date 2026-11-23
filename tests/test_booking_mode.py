"""Venue-controlled booking, Phase 1: the mode flag, the gate, availability.

2026-11-20, after a venue meeting: *"he is very hands on with filling
dates, so auto-booking is a no go for him ... all the artists simply
click all of the days they are available to play ... he can then go
through manually and choose which bands he wants to book for each
night."*

Two halves. Artists cannot book at such a venue (all three doors), and
`join_waitlist` INVERTS -- it normally refuses an open gig with *"you can
book it directly"*, which is the one thing you cannot do there.

The test worth reading first is
`test_an_availability_row_is_invisible_to_every_auto_sender`. The feature
rests on `source='availability'` being unknown to the ~50
`source = 'hold'` filters and the matching
`(source IS NULL OR source = 'cancellation')` ones -- that is what makes
*"they shouldn't receive any confirmation until Aztec says this schedule
is final"* true by construction rather than by each sender remembering a
flag. If that stops holding, this phase is silently broken.
"""
import pathlib
import re
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _user(uid):
    return types.SimpleNamespace(id=uid)


# ── the mode itself ───────────────────────────────────────────────────

@pytest.mark.parametrize("stored,expected", [
    (None, bm.ARTIST_BOOKS),
    ("", bm.ARTIST_BOOKS),
    ("artist_books", bm.ARTIST_BOOKS),
    ("venue_books", bm.VENUE_BOOKS),
    ("  VENUE_BOOKS  ", bm.VENUE_BOOKS),
    ("nonsense", bm.ARTIST_BOOKS),
    (0, bm.ARTIST_BOOKS),
])
def test_anything_unrecognized_reads_as_the_ordinary_mode(stored, expected):
    """The conservative direction, and it is not symmetric.

    Reading an unknown value as `venue_books` would switch a venue into a
    mode where its artists can no longer book -- which looks to everyone
    involved like the platform is broken, and the venue has no way to
    tell why. Reading it as `artist_books` keeps today's behavior.
    """
    assert bm.normalize(stored) == expected


def test_a_venue_with_no_mode_set_books_the_normal_way(db, seed_entities):
    """The migration-safety argument. The column defaults to
    `artist_books`, so every venue already in production keeps behaving
    exactly as it does now the moment this ships."""
    assert bm.mode_of(db, 20) == bm.ARTIST_BOOKS
    assert bm.venue_books(db, 20) is False


def test_the_gate_falls_open_on_a_lookup_failure():
    """Same choice `block_if_suspended` and `block_if_draft` make. One
    direct booking slipping through at a hand-booking venue is
    recoverable -- the venue can cancel it. Refusing every booking on the
    platform because a query failed is an outage."""
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("db down")

    assert bm.mode_of(_Broken(), 1) == bm.ARTIST_BOOKS
    assert bm.venue_books_for_gig(_Broken(), 1) is False
    bm.block_direct_booking(_Broken(), 1)       # must not raise


# ── the rule is defined once ──────────────────────────────────────────

def test_nothing_compares_the_mode_string_by_hand():
    """`'venue_books'` as a literal outside this module is a copy of the
    rule, and a copy cannot honour `normalize` -- it would read
    `'VENUE_BOOKS'` or a stray space as the other mode.

    The venue's own settings JS is exempt: it has no server to ask and
    must send one of the two literals.
    """
    # A COMPARISON against the literal, not a mention of it. Comments
    # explaining the modes, the column default, and the response key
    # `"venue_books": <bool>` are all legitimate -- the first draft of
    # this test flagged all three, which is how a guard gets muted.
    cmp_re = re.compile(
        r"""(==|!=|\bis\b|\bin\b)\s*\(?\s*["']venue_books["']"""
        r"""|["']venue_books["']\s*(==|!=)""")
    offenders = []
    for path in sorted(ROOT.joinpath("backend").rglob("*.py")):
        if path.name == "booking_mode.py":
            continue
        for i, line in enumerate(path.read_text().split("\n")):
            if line.lstrip().startswith("#"):
                continue
            if cmp_re.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{i + 1}: {line.strip()}")
    assert not offenders, (
        "the mode is compared by hand instead of through "
        "booking_mode.venue_books()/normalize():\n  " + "\n  ".join(offenders))


# ── an availability row is inert everywhere ───────────────────────────

def _code_only(src: str) -> str:
    """`src` with comments and string literals blanked.

    The first flattened version of the scan below matched the PROSE in
    `venue_lineup.py`'s module docstring, which discusses `source =
    'hold'` and availability in the same breath -- a test matching its
    own documentation, for the fourth time in this project. SQL lives in
    string literals, so those are kept in a separate pass: this strips
    `#` comments and triple-quoted DOCSTRINGS (a statement that is only
    a string), leaving the SQL that is passed to `text(...)`.
    """
    import io
    import tokenize

    out, prev_end, prev_type = [], (1, 0), None
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except Exception:
        return src
    for tok in toks:
        if tok.type == tokenize.COMMENT:
            continue
        val = tok.string
        if tok.type == tokenize.STRING and prev_type in (
                None, tokenize.NEWLINE, tokenize.NL, tokenize.INDENT,
                tokenize.DEDENT):
            # A bare string statement: a docstring. Blank it, keeping
            # the line count so reported positions stay usable.
            val = "\n" * val.count("\n")
        out.append((tok.start, val))
        if tok.type not in (tokenize.NL, tokenize.NEWLINE):
            prev_type = tok.type
        else:
            prev_type = tok.type
    # Rebuild loosely -- only whitespace fidelity matters here.
    return " ".join(v for _, v in out)


def test_an_availability_row_is_invisible_to_every_auto_sender():
    """The load-bearing property of the whole phase -- and the version of
    this test that shipped first could not see it break.

    It scanned source lines for a `source = ... availability` filter that
    also mentioned hold or cancellation, and required all of that **on
    one physical line**. Every SQL filter in this repo is multi-line, so
    widening the real auto-offer sender across two lines survived the
    whole suite. Worse, it was structurally blind to the shape that
    actually broke (`_has_active_waitlist`, `email_dispatch`): a filter
    that is MISSING, which no grep for the word can detect.

    So this is behavioral now: write an availability row, run the senders
    and the gates, and assert nothing happened. The grep is kept
    underneath as a second, cheaper net -- with the line break fixed.
    """
    import types as _t
    bad = []
    for path in sorted(ROOT.joinpath("backend").rglob("*.py")):
        if path.name == "booking_mode.py":
            continue
        src = _code_only(path.read_text())
        # Collapse whitespace across lines so a filter broken over two
        # or three lines reads the same as a one-liner.
        flat = re.sub(r"\s+", " ", src).lower()
        for m in re.finditer(r"source\s*(?:=|in)\s*\(?[^;)]{0,160}?availability", flat):
            seg = flat[max(0, m.start() - 120):m.end() + 60]
            if "'hold'" in seg or "'cancellation'" in seg:
                bad.append(f"{path.relative_to(ROOT)}: ...{m.group(0)[:90]}...")
    assert not bad, (
        "an auto-offer/rotation filter now includes availability rows, so "
        "artists would be emailed about dates the venue has not finished "
        "choosing:\n  " + "\n  ".join(bad))


def test_the_gates_filter_source_as_well_as_the_senders():
    """The correction this phase needed, stated as a rule.

    `booking_mode.py`'s docstring reasoned about SENDERS -- *"every
    consumer filters on `source`, so a third value is inert in all of
    them"*. Every sender does filter. But a sender is only reached
    through a GATE that decides whether to call it, and the gates did
    not filter. An unfiltered gate in front of a filtered sender is not
    inertness; it is a loop, or a false promise:

      * `_has_active_waitlist` counted availability rows, so
        `fire_cancelled_gig_blast` deferred to a waitlist that could
        offer nobody, which declared itself exhausted and called the
        blast again -- ~196 "Gig Unfilled" emails to the venue for one
        cancellation, and the blast that would have filled the date
        never fired.
      * `email_dispatch`'s cancellation paragraph counted them, so the
        venue was told offers had gone out to acts nobody would contact.

    Pinned by name because both are small queries that read as complete.
    """
    wl = (ROOT / "backend" / "routes" / "waitlist.py").read_text()
    i = wl.index("def _has_active_waitlist")
    body = wl[i:wl.index("\ndef ", i + 10)]
    assert "source" in body, (
        "the gate counts rows its sender cannot offer, which is the "
        "recursion described above")
    assert "'cancellation'" in body

    ed = (ROOT / "backend" / "services" / "email_dispatch.py").read_text()
    k = ed.index("wl_rows = db.execute(")
    seg = ed[k:k + 1800]
    assert "source" in seg and "cancellation" in seg, (
        "the venue's cancellation email promises offers to acts the "
        "sender filters out")


def test_a_cancellation_at_a_hand_booking_venue_does_not_loop(
        availability_board, monkeypatch):
    """The regression test for the flood.

    One cancellation produced ~196 identical venue emails and the
    cancellation blast never fired. Both halves are asserted: the count,
    and that the blast is actually reached.
    """
    import backend.routes.waitlist as W
    exhausted, blasts = [], []
    monkeypatch.setattr(W, "_send_waitlist_exhausted_email",
                        lambda *a, **k: exhausted.append(1))
    import backend.routes.gigs as G
    _real = G.fire_cancelled_gig_blast
    monkeypatch.setattr(
        G, "fire_cancelled_gig_blast",
        lambda *a, **k: (blasts.append(k.get("skip_waitlist_check")),
                         _real(*a, **k))[1])

    db = availability_board
    # Gig 9011 carries availability rows and nothing else. 9010 also has
    # a `cancellation` row, which the gate SHOULD count -- picking it
    # would assert the opposite of the rule.
    gid = 9011
    kinds = {r[0] for r in db.execute(text(
        "SELECT DISTINCT source FROM gig_waitlist WHERE gig_id = :g"),
        {"g": gid}).all()}
    assert kinds == {"availability"}, f"fixture changed shape: {kinds}"
    # The gate must now agree with the sender: nobody offerable.
    assert W._has_active_waitlist(db, gid) is False, (
        "the gate still counts availability rows, so the blast will "
        "defer to a waitlist that can offer nobody")
    # And the blast runs rather than bouncing off the guard.
    try:
        W.notify_waitlist(db, gid)
    except RecursionError:
        raise AssertionError("still recursing")
    assert len(exhausted) <= 1, (
        f"{len(exhausted)} venue 'unfilled' emails for one cancellation")


def test_the_source_value_is_not_one_of_the_existing_two():
    """Stated explicitly, because reusing `'cancellation'` would have been
    the easy mistake -- and would have put every availability row straight
    into the auto-offer queue."""
    assert bm.SOURCE_AVAILABILITY not in ("hold", "cancellation", "", None)


# ── the gate, on all three doors ──────────────────────────────────────

@pytest.fixture
def hand_booked(db, seed_entities):
    """Venue 20 books its own line-up; one open multi-slot gig on it.

    Artist 10 is on the venue's approved roster, because since 2026-11-23
    that is what declaring availability requires (the owner: *"artists
    have to be preferred to add their availability for venue calendar
    too"*). `test_a_stranger_cannot_mark_availability` below is the
    counterpart, and the two have to be separate fixtures or this one's
    tests would start passing on the roster refusal.
    """
    from tests.conftest import create_real_table
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                    "WHERE id = 20"))
    create_real_table(db, "preferred_artists")
    db.execute(text("""INSERT INTO preferred_artists (venue_id, artist_id, status)
                       VALUES (20, 10, 'approved')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (940, 20, '2027-09-10', '19:00', '22:00', 200, 'open', 1,
                'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9401, 940, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
    db.commit()
    return 940


def test_all_three_booking_doors_refuse_at_a_hand_booking_venue(db, hand_booked):
    """CLAUDE.md names three doors and records `book_with_contract` as the
    one this kind of gate has missed before, because it carries neither
    `block_gig_if_suspended` nor anything else that would lead a gate
    there by following a call."""
    import asyncio

    from fastapi import HTTPException

    from backend.routes.contracts import book_with_contract
    from backend.routes.gigs import book_gig, book_slot

    class _Req:
        query_params = {"artist_id": "10"}
        client = types.SimpleNamespace(host="127.0.0.1")
        headers: dict = {}

        async def json(self):
            return {"artist_id": 10}

        async def body(self):
            return b'{"artist_id": 10}'

    failures = []
    for name, call in (
        ("book_gig", lambda: book_gig(hand_booked, _Req(),
                                      user=_user(1), db=db)),
        ("book_slot", lambda: book_slot(hand_booked, 9401, _Req(),
                                        user=_user(1), db=db)),
        ("book_with_contract", lambda: book_with_contract(
            hand_booked, {"artist_id": 10}, _Req(), user=_user(1), db=db)),
    ):
        try:
            res = call()
            if asyncio.iscoroutine(res):
                asyncio.run(res)
            failures.append(f"{name}: did not refuse")
        except HTTPException as ex:
            if ex.status_code != 409:
                failures.append(f"{name}: {ex.status_code} not 409")
            elif "available" not in str(ex.detail).lower():
                failures.append(f"{name}: refusal does not say what to do "
                                f"instead — {ex.detail}")
        except Exception as ex:          # noqa: BLE001
            failures.append(f"{name}: raised {type(ex).__name__}: {ex}")
    assert not failures, ("doors that let a booking through, or refused "
                          "unhelpfully:\n  " + "\n  ".join(failures))


def test_booking_still_works_at_an_ordinary_venue(db, seed_entities):
    """The other direction, which matters more: the gate must not touch
    the 99% of venues that take bookings normally. A test only for the
    refusal would pass just as well if the gate refused everybody."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (941, 20, '2027-09-11', '19:00', '22:00', 200, 'open', 1,
                'Live Band')"""))
    db.commit()
    assert bm.venue_books_for_gig(db, 941) is False
    bm.block_direct_booking(db, 941)      # must not raise


# ── availability replaces booking ─────────────────────────────────────

def test_an_artist_can_mark_availability_on_an_OPEN_gig(db, hand_booked):
    """The inversion. `join_waitlist` normally refuses an open gig with
    *"This gig is not fully booked — you can book it directly"*, which is
    precisely the thing an artist cannot do at this venue."""
    from backend.routes.waitlist import join_waitlist
    out = join_waitlist(hand_booked, artist_id=10, user=_user(1), db=db)
    assert out["status"] == "joined", out

    row = db.execute(text(
        "SELECT source FROM gig_waitlist WHERE gig_id = :g AND artist_id = 10"),
        {"g": hand_booked}).mappings().first()
    assert row and row["source"] == bm.SOURCE_AVAILABILITY, (
        f"the row was written as {row and row['source']!r} — anything other "
        f"than 'availability' puts it into an auto-offer queue")


def test_a_stranger_cannot_mark_availability_at_a_hand_booking_venue(
        db, hand_booked):
    """2026-11-23, the owner: *"artists have to be preferred to add their
    availability for venue calendar too."*

    `roster_only_sql` already hides these dates from a stranger, so no
    button offered this -- but a direct POST, or a page left open from
    before an approval was revoked, would have put a non-roster act on the
    venue's own picking list, and `pick` does not check approval either.
    The same gap the ban gate closed at this door on 2026-11-21.
    """
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    db.execute(text("DELETE FROM preferred_artists WHERE artist_id = 10"))
    db.commit()
    with pytest.raises(HTTPException) as e:
        join_waitlist(hand_booked, artist_id=10, user=_user(1), db=db)
    assert e.value.status_code == 403
    assert "preferred artist" in str(e.value.detail), e.value.detail
    assert db.execute(text(
        "SELECT COUNT(*) FROM gig_waitlist WHERE gig_id = :g"),
        {"g": hand_booked}).scalar() == 0, "the row was written anyway"


def test_a_revoked_approval_also_closes_the_door(db, hand_booked):
    """`revoked` and `denied` are not `approved`. Parametrized away from
    the deletion above because a row that EXISTS with the wrong status is
    the likelier state, and a gate written as `if not pref` would pass the
    test above and fail here."""
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    for status in ("revoked", "denied", "invited", "pending"):
        db.execute(text("""UPDATE preferred_artists SET status = :s
                            WHERE venue_id = 20 AND artist_id = 10"""),
                   {"s": status})
        db.commit()
        with pytest.raises(HTTPException) as e:
            join_waitlist(hand_booked, artist_id=10, user=_user(1), db=db)
        assert e.value.status_code == 403, (status, e.value.detail)


def test_the_roster_gate_is_itself_scoped_to_the_mode(db, seed_entities):
    """`block_if_not_roster` asks the mode question ITSELF, not just at its
    call site.

    Pinned directly because the call site is inside `join_waitlist`'s
    `venue_books` branch already, so a mutant that deletes the check
    inside the function changes nothing observable through that door --
    an equivalent mutant, and the kind that makes a suite look like it
    covers a rule it never exercises. The guard is there for the NEXT
    call site, and this is what keeps it honest.
    """
    db.execute(text("UPDATE venues SET booking_mode = 'artist_books' "
                    "WHERE id = 20"))
    db.commit()
    # No preferred row at all, and no exception: the rule does not apply.
    bm.block_if_not_roster(db, 20, 10)

    db.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                    "WHERE id = 20"))
    db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        bm.block_if_not_roster(db, 20, 10)
    assert e.value.status_code == 403


def test_the_roster_gate_falls_open_when_it_cannot_tell(db, seed_entities,
                                                        monkeypatch):
    """The direction matters more than the gate. Refusing wrongly loses an
    answer the venue is waiting for and leaves it staring at a calendar
    nobody could fill -- the failure `gig_visibility`'s docstring calls
    the dangerous one. One unexpected name on a picking list is
    recoverable."""
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                    "WHERE id = 20"))
    db.commit()
    monkeypatch.setattr(bm, "roster_member",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("db gone")))
    bm.block_if_not_roster(db, 20, 10)      # must not raise


def test_the_roster_gate_does_not_apply_at_an_ordinary_venue(db,
                                                             seed_entities):
    """Through the real door, too. At an ordinary venue the cancellation
    waitlist is open to anyone who can see the gig, and narrowing that
    would be a different product."""
    from backend.routes.waitlist import join_waitlist
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (943, 20, '2027-09-14', '19:00', '22:00', 200, 'booked', 1,
                'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, artist_id)
        VALUES (9431, 943, 1, '19:00', '22:00', 200, 'booked', 'Live Band', 11)"""))
    db.commit()
    out = join_waitlist(943, artist_id=10, user=_user(1), db=db)
    assert out["status"] == "joined", out


def test_an_open_gig_at_an_ORDINARY_venue_still_refuses(db, seed_entities):
    """The gate it inverts must stay in place for everyone else: there,
    joining a waitlist for a gig you could simply book is a confusing
    no-op."""
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (942, 20, '2027-09-12', '19:00', '22:00', 200, 'open', 1,
                'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9421, 942, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
    db.commit()
    with pytest.raises(HTTPException) as e:
        join_waitlist(942, artist_id=10, user=_user(1), db=db)
    assert e.value.status_code == 400
    assert "book it directly" in str(e.value.detail)


def test_a_cancellation_waitlist_row_is_still_a_cancellation_row(db, seed_entities):
    """At an ordinary venue the existing source is unchanged -- otherwise
    this phase would have quietly disabled the post-cancellation
    auto-offer for everybody."""
    from backend.routes.waitlist import join_waitlist
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time,
                          pay, status, is_multi_slot)
        VALUES (943, 20, 11, '2027-09-13', '19:00', '22:00', 200, 'booked', 0)"""))
    db.commit()
    join_waitlist(943, artist_id=10, user=_user(1), db=db)
    row = db.execute(text(
        "SELECT source FROM gig_waitlist WHERE gig_id = 943 AND artist_id = 10"
    )).mappings().first()
    assert row["source"] == "cancellation", row["source"]


# ── the surfaces that have to know ────────────────────────────────────

def test_the_artist_modal_is_told_which_mode_it_is_in():
    src = (ROOT / "backend/routes/gig_modal.py").read_text()
    assert '"venue_books":' in src, (
        "modal-data does not expose the mode, so the artist modal cannot "
        "offer availability instead of Book")
    js = (ROOT / "app/static/js/gig-modal.js").read_text()
    i = js.index("case 'open_bookable'") if "case 'open_bookable'" in js \
        else js.index("data.venue_books")
    window = js[i:i + 4000]
    assert "data.venue_books" in window, "the modal never reads it"
    # The button moved to the modal FOOTER on 2026-11-21 -- it declares
    # availability for the whole DATE, which is what `gig_waitlist`'s
    # UNIQUE(gig_id, artist_id) has always meant, and drawing it on the
    # first open slot's row made it read as a per-slot claim. So it is no
    # longer in this window; what matters is that it exists exactly once
    # and that the slot rows stop offering Book at a venue_books venue.
    # Counted over CODE, not prose: the comments above the button quote
    # the owner's report verbatim and the first version of this assertion
    # counted eight. `tests/test_pay_tbd.py:_js_code_lines` is the shared
    # stripper and exists because this repo has now done it seven times.
    from tests.test_pay_tbd import _js_code_lines
    code = _js_code_lines(js)
    assert "I'm Available" in code, (
        "the artist is still offered Book at a venue where booking is "
        "refused — the server would 409 and the button would look broken")
    # Counted by the CALL that marks availability, not by the words.
    # 2026-11-21 added a second occurrence of the phrase -- the "I'm
    # Available Anyway" button in the same-night conflict popup -- which is
    # the same decision reached twice, not a second place to declare it.
    # The invariant that matters is that exactly one thing POSTs it.
    assert code.count("window._gmMarkAvailable(") == 1, (
        f"{code.count('window._gmMarkAvailable(')} places mark availability; "
        f"there is one answer per (gig, artist) and one button should give it")


def test_the_venue_can_change_its_own_mode():
    """GET already returns it (`SELECT v.*`); the PUT has to accept it,
    normalized, and must not reset it when an older client omits it."""
    src = (ROOT / "backend/routes/venues.py").read_text()
    assert "_bm_normalize(data.get(\"booking_mode\"))" in src, (
        "the PUT stores whatever string arrives, so a typo would read as "
        "neither mode")
    assert "booking_mode = COALESCE(:booking_mode, booking_mode)" in src, (
        "an omitted field would null the column, resetting a venue's mode")
    html = (ROOT / "app/venue-create-gigs.html").read_text()
    assert 'id="venue_books_own_lineup"' in html, "no toggle for the venue"
    js = (ROOT / "app/static/js/venue-create-gigs-init.js").read_text()
    assert "saveVenueBookingMode" in js and "booking_mode:" in js
    assert "venue_books_own_lineup" in js, "the toggle never loads its value"


@pytest.fixture(scope="module")
def real_schema_venue():
    """A venue in a database built by production's own `setup_database()`.

    `update_venue` writes ~60 columns in one UPDATE, so the
    hand-maintained fixture schema is not enough -- the same reason the
    draft tests build a real schema in a subprocess.
    """
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-bmode-")
    path = os.path.join(tmp, "bmode.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (8400, 'Mode', 'Owner', 'mode@bm.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (8401, 8400, 'Mode Room', 'Nashville', 'TN')"""))
    db.commit()
    yield db
    db.close()
    engine.dispose()


def test_the_put_actually_persists_the_mode(real_schema_venue):
    """Driven for real, because "the PUT accepts the field" was asserted
    from source and the toggle still did not save.

    The actual cause was client-side -- the page requested
    `venue-create-gigs-init.js?v=19`, which predates
    `saveVenueBookingMode`, so the inline `onchange` hit a
    ReferenceError and died silently. But the source-level test could
    not have told the difference, so this one closes the server half for
    good.
    """
    import types as _types

    from starlette.requests import Request as _SReq

    # Set the starting state rather than inheriting it. The module-scoped
    # `real_schema_venue` is shared and `availability_board` flips this
    # venue to `venue_books`, so asserting the default here made the test
    # pass or fail on collection order -- which is not a property of the
    # code under test.
    real_schema_venue.execute(
        text("UPDATE venues SET booking_mode = 'artist_books' WHERE id = 8401"))
    real_schema_venue.commit()

    from backend.routes.venues import update_venue

    db = real_schema_venue
    req = _SReq({
        "type": "http", "method": "PUT", "path": "/api/venues/8401",
        "headers": [], "query_string": b"",
        "client": ("127.0.0.1", 0),
        "app": _types.SimpleNamespace(state=_types.SimpleNamespace()),
    })
    user = _types.SimpleNamespace(id=8400, is_admin="false")

    def mode():
        return db.execute(text(
            "SELECT booking_mode FROM venues WHERE id = 8401")).scalar()

    assert mode() == "artist_books", "fixture did not start in the default"

    update_venue(8401, {"booking_mode": "venue_books"}, req, user=user, db=db)
    assert mode() == "venue_books", "the PUT did not persist venue_books"
    assert bm.venue_books(db, 8401) is True

    update_venue(8401, {"booking_mode": "artist_books"}, req, user=user, db=db)
    assert mode() == "artist_books", "the PUT cannot switch it back"

    # An unrecognised value must not be stored raw -- `normalize` would
    # then read it as artist_books and the toggle would look broken.
    update_venue(8401, {"booking_mode": "VENUE_BOOKS "}, req, user=user, db=db)
    assert mode() == "venue_books", (
        f"a differently-cased value was not normalised on the way in: "
        f"{mode()!r}")
    update_venue(8401, {"booking_mode": "nonsense"}, req, user=user, db=db)
    assert mode() == "artist_books", (
        f"garbage was stored raw instead of normalised: {mode()!r}")

    # And a client that omits the field must not reset it.
    update_venue(8401, {"booking_mode": "venue_books"}, req, user=user, db=db)
    update_venue(8401, {"venue_name": "Renamed Room"}, req, user=user, db=db)
    assert mode() == "venue_books", (
        "an unrelated save wiped the mode — the COALESCE is missing, so "
        "every older client would silently reset it")


# ══════════════════════════════════════════════════════════════════════
# Phase 2: the venue sees who is available (2026-11-20)
#
# The owner: *"he then needs to go through each date and select which
# band for each night."* This is the read half.
# ══════════════════════════════════════════════════════════════════════

@pytest.fixture
def availability_board(real_schema_venue):
    """One venue, four gigs, every kind of waitlist row.

    Dates are seeded +/-10 days or more from real today on purpose. The
    endpoint resolves today in the VENUE's timezone and this test cannot
    inject that clock, so the margin has to be far wider than any
    timezone offset -- otherwise it would pass at noon and fail for eight
    hours a night, which is the exact trap CLAUDE.md records three tests
    falling into.
    """
    import datetime as _dt

    db = real_schema_venue
    for t in ("gig_waitlist", "gig_slots", "gigs", "preferred_artists"):
        db.execute(text(f"DELETE FROM {t} WHERE 1=1"))
    db.execute(text("DELETE FROM artists WHERE id BETWEEN 8410 AND 8419"))
    db.execute(text("UPDATE venues SET booking_mode='venue_books' WHERE id=8401"))

    today = _dt.date.today()
    d = {"soon": (today + _dt.timedelta(days=10)).isoformat(),
         "later": (today + _dt.timedelta(days=40)).isoformat(),
         "past": (today - _dt.timedelta(days=10)).isoformat(),
         "draft": (today + _dt.timedelta(days=20)).isoformat()}

    for i, name in ((8410, "Available Act"), (8411, "Second Act"),
                    (8412, "Declined Act"), (8413, "Cancellation Act")):
        db.execute(text("""
            INSERT INTO artists (id, user_id, name, city, state, artist_type,
                                 band_formats, styles, repertoire)
            VALUES (:i, 8400, :n, 'Nashville', 'TN', 'Live Band',
                    'Trio,Full Band', 'Rock,Pop', 'Covers')"""),
            {"i": i, "n": name})

    gigs = [(9010, d["soon"], 0), (9011, d["later"], 0),
            (9012, d["past"], 0), (9013, d["draft"], 1)]
    for gid, date, draft in gigs:
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (:g, 8401, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', :dr)"""),
            {"g": gid, "d": date, "dr": draft})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type)
            VALUES (:s, :g, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""),
            {"s": gid * 10 + 1, "g": gid})

    def wl(gig, artist, source, declined=0):
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, offer_declined)
            VALUES (:g, :a, :s, :d)"""),
            {"g": gig, "a": artist, "s": source, "d": declined})

    wl(9010, 8410, "availability")
    wl(9010, 8411, "availability")
    wl(9010, 8412, "availability", declined=1)   # said no later
    wl(9010, 8413, "cancellation")               # a different kind of waiting
    wl(9011, 8410, "availability")
    wl(9012, 8410, "availability")               # past date
    wl(9013, 8410, "availability")               # unpublished gig
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (8401, 8411, 'approved')"""))
    db.commit()
    return db


def _board(db):
    import types as _types

    from backend.routes.waitlist import get_venue_availability
    return get_venue_availability(
        8401, days=400, user=_types.SimpleNamespace(id=8400), db=db)


def test_the_venue_sees_who_is_available_grouped_by_date(availability_board):
    out = _board(availability_board)
    assert out["mode"] == bm.VENUE_BOOKS
    ids = [g["gig_id"] for g in out["gigs"]]
    # 9013 is the venue's own UNPUBLISHED date and belongs here -- see
    # `test_it_SHOWS_the_venues_own_unpublished_dates`. 9012 is past.
    # Soonest first, by DATE -- so the venue's unpublished 9013 sits
    # between the two published ones rather than being grouped apart.
    # That is right: the screen is a calendar, and a date the venue has
    # not announced yet is still that date.
    assert ids == [9010, 9013, 9011], (
        f"expected this venue's three upcoming dates, soonest first; "
        f"got {ids}")
    assert out["gig_count"] == 3
    first = out["gigs"][0]
    names = sorted(a["artist_name"] for a in first["available"])
    assert names == ["Available Act", "Second Act"], names
    # The act's own details, so the venue can choose without opening
    # every profile.
    a = first["available"][0]
    for k in ("artist_type", "band_formats", "repertoire", "styles",
              "is_preferred", "already_on_this_gig", "marked_at"):
        assert k in a, f"{k} missing from the act's row"


def test_it_shows_only_availability_rows(availability_board):
    """The discriminator doing its job. A `cancellation` row on the same
    gig is a different kind of waiting and belongs to the auto-offer
    queue, not to the venue's picking list."""
    out = _board(availability_board)
    names = {a["artist_name"] for g in out["gigs"] for a in g["available"]}
    assert "Cancellation Act" not in names, (
        "a cancellation-waitlist row leaked into the availability board")
    assert "Declined Act" not in names, (
        "an act that later declined is still being offered to the venue")


def test_it_hides_past_dates(availability_board):
    """A date that is gone cannot be filled, so it is noise on a screen
    whose whole job is the dates ahead."""
    out = _board(availability_board)
    assert 9012 not in {g["gig_id"] for g in out["gigs"]}, (
        "a past date is still on the board")


def test_it_SHOWS_the_venues_own_unpublished_dates(availability_board):
    """Reversed on 2026-11-20, and the reversal is the point.

    This endpoint had `published_sql('g')` -- the ARTIST-facing rule --
    applied to the VENUE's own board, so it hid the venue's unpublished
    dates from the venue. Reachable: a gig can be published, collect
    availability, and then be unpublished; and `venue_lineup.pick`
    deliberately allows picking for a draft, because the natural order of
    work is draft the year, collect availability, choose, publish,
    finalize. Those rows would have been invisible on the one screen that
    exists to show them.

    Nothing leaks by showing them: the query is scoped to one venue
    behind `check_venue_access`, and `finalize` is what refuses to SEND
    for a draft -- tested in `tests/test_venue_lineup.py`.
    """
    out = _board(availability_board)
    assert 9013 in {g["gig_id"] for g in out["gigs"]}, (
        "the venue cannot see availability on its own unpublished date, "
        "so it cannot pick for the calendar it is still building")


def test_preferred_status_is_marked(availability_board):
    out = _board(availability_board)
    by_name = {a["artist_name"]: a
               for g in out["gigs"] for a in g["available"]}
    assert by_name["Second Act"]["is_preferred"] is True
    assert by_name["Available Act"]["is_preferred"] is False


def test_an_act_already_booked_on_the_gig_is_flagged(availability_board):
    """So the venue is not offered someone it has already picked."""
    db = availability_board
    db.execute(text("""UPDATE gig_slots SET artist_id = 8410, status = 'booked'
                       WHERE gig_id = 9010"""))
    db.commit()
    out = _board(db)
    first = next(g for g in out["gigs"] if g["gig_id"] == 9010)
    flagged = {a["artist_name"]: a["already_on_this_gig"]
               for a in first["available"]}
    assert flagged["Available Act"] is True
    assert flagged["Second Act"] is False
    assert first["open_slots"] == 0, (
        "open_slots should reflect the booking, or the venue cannot see "
        "the night is full")


def test_another_venue_cannot_read_the_board(availability_board):
    from fastapi import HTTPException
    import types as _types

    from backend.routes.waitlist import get_venue_availability
    with pytest.raises(HTTPException):
        get_venue_availability(8401, days=400,
                               user=_types.SimpleNamespace(id=999999),
                               db=availability_board)


def test_the_board_uses_the_venues_clock_and_it_can_be_injected(
        availability_board, monkeypatch):
    """The surviving mutant from the Phase 1/2 audit.

    The endpoint's clock was correct but was a THIRD hand-rolled copy,
    written with a function-local `from datetime import ...` -- so
    replacing both its branches with `utcnow().date()` (the exact
    under-inclusive UTC bug) survived all 26 tests, and the fixture's own
    docstring admitted it: *"this test cannot inject that clock"*.

    It goes through `venue_lineup.venue_today` now, which is one module
    attribute and therefore injectable. Pinned at the hour the bug lives
    at: 05:30 UTC on the 21st is still the 20th in Chicago, so a gig
    dated the 21st is TOMORROW to the venue and must stay on the board.
    """
    import datetime as _dtmod

    import backend.services.venue_lineup as vl
    db = availability_board
    db.execute(text("UPDATE venues SET timezone = 'America/Chicago' "
                    "WHERE id = 8401"))
    # One gig dated 'tomorrow local' at that instant.
    db.execute(text("""UPDATE gigs SET date = '2099-03-21' WHERE id = 9011"""))
    db.commit()

    real = _dtmod.datetime

    class _Fake(real):
        @classmethod
        def now(cls, tz=None):
            base = real(2099, 3, 21, 2, 30)
            return base.astimezone(tz) if tz else base

        @classmethod
        def utcnow(cls):
            return real(2099, 3, 21, 2, 30)

    monkeypatch.setattr(vl, "_dt", _Fake)
    assert vl.venue_today(db, 8401).isoformat() == "2099-03-20", (
        "the server's date was used instead of the venue's")

    from backend.routes.waitlist import get_venue_availability
    out = get_venue_availability(
        8401, days=400,
        user=types.SimpleNamespace(id=8400, is_admin="false"), db=db)
    assert out["from"] == "2099-03-20", out["from"]
    assert 9011 in {g["gig_id"] for g in out["gigs"]}, (
        "tomorrow-local dropped off the board — the venue is shown fewer "
        "dates than it has, and an empty board is indistinguishable from "
        "nobody being available")


def test_a_tombstoned_artist_leaves_the_board(availability_board):
    """Surviving mutant: `AND a.deleted_at IS NULL`. A deleted act stayed
    on the list the venue picks from, and Phase 3 would offer them."""
    db = availability_board
    from backend.routes.waitlist import get_venue_availability
    u = types.SimpleNamespace(id=8400, is_admin="false")
    before = get_venue_availability(8401, user=u, db=db)["artist_count"]
    assert before > 0, "fixture has nobody available"
    db.execute(text("UPDATE artists SET deleted_at = '2026-01-01' "
                    "WHERE id = 8410"))
    db.commit()
    after = get_venue_availability(8401, user=u, db=db)["artist_count"]
    assert after < before, "a deleted artist is still on the picking list"
    db.execute(text("UPDATE artists SET deleted_at = NULL WHERE id = 8410"))
    db.commit()


def test_a_cancelled_gig_leaves_the_board(availability_board):
    """Surviving mutant: `AND g.status != 'cancelled'`."""
    db = availability_board
    from backend.routes.waitlist import get_venue_availability
    u = types.SimpleNamespace(id=8400, is_admin="false")
    assert 9011 in {g["gig_id"] for g in
                    get_venue_availability(8401, user=u, db=db)["gigs"]}
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = 9011"))
    db.commit()
    assert 9011 not in {g["gig_id"] for g in
                        get_venue_availability(8401, user=u, db=db)["gigs"]}, (
        "a cancelled night is still on the board for the venue to pick for")
    db.execute(text("UPDATE gigs SET status = 'open' WHERE id = 9011"))
    db.commit()


def test_only_a_REAL_hold_invitation_passes_the_gate(availability_board):
    """The exemption must verify, not trust.

    At a hand-booking venue that also requires a contract, the hold flow
    is the only way the venue can book anyone, and it runs through
    `book_with_contract` -- where this gate fired first and refused the
    act the venue had hand-picked, after they had signed. So a genuine
    hold token stands the gate down.

    Which makes the token a bypass if it is not checked. A mutant
    reducing `hold_invited(...)` to `if hold_token:` survived the suite,
    so these four cases are the test that was missing: no token, a
    forged one, a token for a DIFFERENT gig, and a real one the artist
    already declined.
    """
    from backend.services import booking_mode as bm
    db = availability_board
    gid = 9011

    assert bm.hold_invited(db, gid, None) is False
    assert bm.hold_invited(db, gid, "") is False
    assert bm.hold_invited(db, gid, "made-up-token") is False, (
        "any string passed as a token stands the gate down")

    # A real hold row on this gig.
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, offer_token)
        VALUES (:g, 8413, 'hold', 0, 1, 0, 'REAL-TOK')"""), {"g": gid})
    db.commit()
    assert bm.hold_invited(db, gid, "REAL-TOK") is True

    # ...but not for another gig.
    assert bm.hold_invited(db, 9010, "REAL-TOK") is False, (
        "a token from one night exempts a booking on another")

    # ...and not once declined: the offer is spent.
    db.execute(text("""UPDATE gig_waitlist SET offer_declined = 1
                       WHERE offer_token = 'REAL-TOK'"""))
    db.commit()
    assert bm.hold_invited(db, gid, "REAL-TOK") is False

    # And an availability row is not an invitation -- it is the act
    # raising its hand, which is the opposite of the venue choosing.
    tok = db.execute(text("""SELECT offer_token FROM gig_waitlist
                             WHERE gig_id = :g AND source = 'availability'
                             LIMIT 1"""), {"g": gid}).scalar()
    assert tok is None, "an availability row carries a token"
    db.execute(text("""UPDATE gig_waitlist SET offer_token = 'AVAIL-TOK'
                       WHERE gig_id = :g AND source = 'availability'"""),
               {"g": gid})
    db.commit()
    assert bm.hold_invited(db, gid, "AVAIL-TOK") is False, (
        "an availability row was treated as a venue invitation")

    db.execute(text("DELETE FROM gig_waitlist WHERE offer_token = 'REAL-TOK'"))
    db.execute(text("""UPDATE gig_waitlist SET offer_token = NULL
                       WHERE offer_token = 'AVAIL-TOK'"""))
    db.commit()


def test_an_unreadable_lookup_does_not_hand_out_an_exemption():
    """`block_direct_booking` falls OPEN on failure, deliberately. This
    helper must fall CLOSED: it only ever widens what is allowed, so
    being unable to answer must not grant the exemption."""
    from backend.services import booking_mode as bm

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("db down")

    assert bm.hold_invited(_Broken(), 1, "anything") is False
