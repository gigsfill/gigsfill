"""The venue's running record of one artist, and the one sentence in it that
could have been a lie.

2026-12-22, the owner: *"do we have a place where venue user can keep track
of notes about artist? ... if they cancel a gig, pain to deal with etc? ...
auto fill info in here that we track in the site, like messages, etc, if
they cancel a gig we should auto add a line so user see it, date and note"*.

Two things are pinned here and the second is the reason this file exists.

**The notepad is a LOG.** `venue_artist_notes` keeps one row per entry, like
`venue_prospect_notes`, because working with an act is a sequence of things
that happened and a single overwritable box means each one erases the last.

**A cancellation line must say who cancelled, or say nothing.**
`gig_cancelled_artists` has recorded BOTH directions since May 2026, on
purpose -- the venue-cancels branch of `cancel_gig` writes it so the re-blast
does not reach the act just taken off the night, and its own comment at that
call site says so. So a note derived from that table alone would print *"they
cancelled"* onto a real act's reliability record for a night the VENUE called
off: an accurate-sounding sentence saying the opposite of the truth, which is
this repo's recurring worst case. `cancelled_by` was added the same day and
every call site passes it; a row from before it says the neutral thing rather
than the likely one, because a guess here is an accusation.

Note what a source-text assertion could not have caught: the venue and artist
arms of `cancel_gig` are twenty lines apart and `delete_gig_with_slots` --
the button the venue UI's Cancel Gig actually calls -- is four thousand lines
away, so "is the attribution passed?" is asked of the AST per CALL SITE here,
not of the file. Three of the five sites would pass a grep for
`cancelled_by=` in the enclosing function either way, since those functions
already name the variable for the emails.
"""
import ast
import io
import pytest
from sqlalchemy import text

from backend.services import venue_artist_log as val


# ── fixture ─────────────────────────────────────────────────────────────
def _seed(db):
    db.execute(text("INSERT INTO users (id, email, password, first_name, last_name) "
                    "VALUES (1, 'v@example.com', 'x', 'Vic', 'Manager')"))
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, city, state) "
                    "VALUES (10, 1, 'The Room', 'Shawnee', 'KS')"))
    db.execute(text("INSERT INTO artists (id, user_id, name) VALUES (20, 1, 'Faultline')"))
    db.commit()
    return {"venue": 10, "artist": 20}


def _gig(db, gig_id, date, title="", status="open"):
    db.execute(text("INSERT INTO gigs (id, venue_id, date, title, status) "
                    "VALUES (:g, 10, :d, :t, :s)"),
               {"g": gig_id, "d": date, "t": title, "s": status})
    db.commit()


def _titles(entries):
    return [e["title"] for e in entries]


# ── the notepad is a log, not a box ─────────────────────────────────────
def test_a_second_note_does_not_erase_the_first(db):
    """The whole reason this is rows and not a column on preferred_artists."""
    e = _seed(db)
    for body in ("Cancelled two days out.", "Sound guy said they were easy."):
        db.execute(text("INSERT INTO venue_artist_notes "
                        "(venue_id, artist_id, note_date, body, author_user_id) "
                        "VALUES (10, 20, '2026-12-20', :b, 1)"), {"b": body})
    db.commit()
    entries, failed = val.timeline(db, e["venue"], e["artist"])
    notes = [x for x in entries if x["source"] == "note"]
    assert len(notes) == 2, "a note overwrote the one before it"
    assert {n["body"] for n in notes} == {"Cancelled two days out.",
                                          "Sound guy said they were easy."}
    assert failed == [], failed


def test_a_note_names_who_on_the_team_wrote_it(db):
    """A venue is a team; "showed up late" is worth more attributed."""
    e = _seed(db)
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, note_date, body, author_user_id) "
                    "VALUES (10, 20, '2026-12-20', 'Late load-in.', 1)"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    note = [x for x in entries if x["source"] == "note"][0]
    assert note["author"] == "Vic Manager"


def test_the_record_is_newest_first(db):
    e = _seed(db)
    for d, b in (("2026-01-02", "old"), ("2026-11-30", "newer")):
        db.execute(text("INSERT INTO venue_artist_notes "
                        "(venue_id, artist_id, note_date, body) "
                        "VALUES (10, 20, :d, :b)"), {"d": d, "b": b})
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    bodies = [x["body"] for x in entries if x["source"] == "note"]
    assert bodies == ["newer", "old"], bodies


def test_a_note_with_no_date_of_its_own_is_dated_when_it_was_typed(db):
    """NOT undated. `note_date` is the day the note is ABOUT and the route
    fills it with the venue's today, so NULL only reaches here from a direct
    write -- and `created_at` is the honest answer for one of those, rather
    than a blank that would sort the row to one end of the record for no
    reason the reader can see.

    (This test replaced one asserting the opposite. The first draft claimed a
    dateless note sorts LAST and the suite said otherwise: the premise was
    wrong, not the code.)
    """
    e = _seed(db)
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, note_date, body, created_at) "
                    "VALUES (10, 20, NULL, 'no date', '2026-03-04 10:00:00')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    row = [x for x in entries if x["body"] == "no date"][0]
    assert row["date"] == "2026-03-04", row


def test_a_derived_row_with_no_date_at_all_sorts_last(db):
    """The empty-sort-key half, which a typed note cannot reach.

    `gigs.date` is NOT NULL in production as well as in the fixture, so the
    reachable shape is the EMPTY STRING, not NULL -- a test using NULL here
    would be pinning a state the schema forbids. An undated gig is
    unreadable, and parking an unreadable line at the TOP of a reliability
    record is the worst place for it.
    """
    e = _seed(db)
    db.execute(text("INSERT INTO gigs (id, venue_id, date, status) "
                    "VALUES (109, 10, '', 'open')"))
    db.execute(text("INSERT INTO gig_slots (gig_id, slot_number, artist_id, status) "
                    "VALUES (109, 1, 20, 'booked')"))
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, note_date, body) "
                    "VALUES (10, 20, '2020-01-01', 'ancient')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    assert entries[-1].get("gig_id") == 109, _titles(entries)


# ── the sentence that could have been a lie ─────────────────────────────
@pytest.mark.parametrize("by,expected", [
    ("artist", "They cancelled this booking"),
    ("venue", "You cancelled this booking"),
    ("expired", "Contract hold expired — they never signed"),
])
def test_a_cancellation_says_which_side_ended_it(db, by, expected):
    e = _seed(db)
    _gig(db, 100, "2026-12-19", "Friday")
    db.execute(text("INSERT INTO gig_cancelled_artists "
                    "(gig_id, artist_id, cancelled_by, cancelled_at) "
                    "VALUES (100, 20, :by, '2026-12-17 09:00:00')"), {"by": by})
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    assert expected in _titles(entries), _titles(entries)


def test_a_venue_cancellation_is_never_blamed_on_the_artist(db):
    """The bug this column exists for, stated as the thing that must not
    happen. `gig_cancelled_artists` holds a row either way, so without the
    attribution this night reads as the act letting the venue down."""
    e = _seed(db)
    _gig(db, 101, "2026-12-19")
    db.execute(text("INSERT INTO gig_cancelled_artists "
                    "(gig_id, artist_id, cancelled_by, cancelled_at) "
                    "VALUES (101, 20, 'venue', '2026-12-17 09:00:00')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    joined = " | ".join(_titles(entries))
    assert "They cancelled" not in joined, joined
    assert "You cancelled this booking" in joined, joined


def test_an_unattributed_cancellation_accuses_nobody(db):
    """A row written before 2026-12-22. The neutral wording is the one thing
    true of every value the column could have held; guessing the likely one
    is a false mark on a real act."""
    e = _seed(db)
    _gig(db, 102, "2026-06-01")
    db.execute(text("INSERT INTO gig_cancelled_artists "
                    "(gig_id, artist_id, cancelled_by, cancelled_at) "
                    "VALUES (102, 20, NULL, '2026-05-30 12:00:00')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    joined = " | ".join(_titles(entries))
    assert val.UNATTRIBUTED_CANCEL in joined, joined
    for word in ("They cancelled", "You cancelled", "never signed"):
        assert word not in joined, f"{word!r} guessed from a NULL attribution"


def test_a_cancelled_night_is_not_also_listed_as_a_booking(db):
    """The gig is in both the cancellation table and the booking linkage; one
    line per night, or the record double-counts the act's history."""
    e = _seed(db)
    _gig(db, 103, "2026-12-19")
    db.execute(text("INSERT INTO gig_slots (gig_id, slot_number, artist_id, status) "
                    "VALUES (103, 1, 20, 'cancelled')"))
    db.execute(text("INSERT INTO gig_cancelled_artists "
                    "(gig_id, artist_id, cancelled_by, cancelled_at) "
                    "VALUES (103, 20, 'artist', '2026-12-17 09:00:00')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    for_gig = [x for x in entries if x.get("gig_id") == 103]
    assert len(for_gig) == 1, _titles(for_gig)
    assert for_gig[0]["source"] == "cancellation"


def test_the_cancellation_is_dated_by_when_they_cancelled(db):
    """Not by the night. "Three weeks out" and "the morning of" are very
    different facts about an act, and the night's date is in the body."""
    e = _seed(db)
    _gig(db, 104, "2026-12-19", "Friday")
    db.execute(text("INSERT INTO gig_cancelled_artists "
                    "(gig_id, artist_id, cancelled_by, cancelled_at) "
                    "VALUES (104, 20, 'artist', '2026-11-02 09:00:00')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    row = [x for x in entries if x.get("gig_id") == 104][0]
    assert row["date"] == "2026-11-02", row
    assert "2026-12-19" in row["body"], row["body"]


# ── the rest of the automatic half ──────────────────────────────────────
def test_messages_from_both_tables_reach_the_record(db):
    """`gig_messages` is the per-booking thread and `venue_artist_messages`
    the pre-booking pair thread, and both feed the unread badge -- so reading
    one of them would make this record disagree with the badge."""
    e = _seed(db)
    _gig(db, 105, "2026-12-19")
    db.execute(text("INSERT INTO gig_slots (gig_id, slot_number, artist_id, status) "
                    "VALUES (105, 1, 20, 'booked')"))
    db.execute(text("INSERT INTO venue_artist_messages "
                    "(venue_id, artist_id, sender_user_id, sender_type, sender_name, body, created_at) "
                    "VALUES (10, 20, 1, 'artist', 'Faultline', 'Can we load in at 6?', '2026-12-10 10:00:00')"))
    db.execute(text("INSERT INTO gig_messages "
                    "(gig_id, sender_user_id, sender_type, sender_name, body, created_at) "
                    "VALUES (105, 1, 'venue', 'Vic', 'Door is round the back.', '2026-12-18 10:00:00')"))
    db.commit()
    entries, failed = val.timeline(db, e["venue"], e["artist"])
    bodies = [x["body"] for x in entries if x["source"] == "message"]
    assert "Can we load in at 6?" in bodies, bodies
    assert "Door is round the back." in bodies, bodies
    assert failed == [], failed


def test_an_offer_they_turned_down_says_so(db):
    e = _seed(db)
    _gig(db, 106, "2026-12-26")
    db.execute(text("INSERT INTO gig_waitlist "
                    "(gig_id, artist_id, offer_sent, offer_sent_at, offer_declined, "
                    " decline_reason, source) "
                    "VALUES (106, 20, 1, '2026-12-01 10:00:00', 1, 'Out of town', 'hold')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    row = [x for x in entries if x["source"] == "offer"][0]
    assert row["title"] == "They turned down this offer"
    assert "Out of town" in row["body"], row["body"]


def test_a_decline_is_an_answer_not_a_silence(db):
    e = _seed(db)
    _gig(db, 107, "2026-12-26")
    db.execute(text("INSERT INTO gig_artist_declines (gig_id, artist_id, created_at) "
                    "VALUES (107, 20, '2026-12-02 10:00:00')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    assert "They said they could not play this night" in _titles(entries)


def test_the_per_night_notes_already_written_show_up_here(db):
    """`venue_gig_notes` predates this screen by seven months and holds live
    rows. Leaving them out would make the one page headed "everything about
    this act" the only place they are not."""
    e = _seed(db)
    _gig(db, 108, "2026-10-04")
    db.execute(text("INSERT INTO venue_gig_notes (venue_id, gig_id, artist_id, notes) "
                    "VALUES (10, 108, 20, 'Great crowd response.')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    row = [x for x in entries if x["source"] == "gig_note"][0]
    assert row["kind"] == "note", "a note the venue typed is not an automatic line"
    assert row["body"] == "Great crowd response."
    assert row.get("note_id") is None, (
        "a per-night note must NOT be editable from this screen -- it has an "
        "editor in Past Gigs, and two editors for one row can disagree")


def test_nothing_of_another_venues_leaks_in(db):
    e = _seed(db)
    db.execute(text("INSERT INTO venues (id, user_id, venue_name) VALUES (11, 1, 'Other Room')"))
    db.execute(text("INSERT INTO venue_artist_notes (venue_id, artist_id, body) "
                    "VALUES (11, 20, 'not yours')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    assert all(x["body"] != "not yours" for x in entries)


def test_a_broken_source_costs_one_kind_of_line_not_the_record(db):
    """An exception that escaped would empty the screen, and an empty record
    tells the venue this act has no history with them -- the same class of
    accurate-sounding falsehood as the cancellation above. So a failure is
    contained AND reported, never swallowed into a convincing blank."""
    e = _seed(db)
    db.execute(text("INSERT INTO venue_artist_notes (venue_id, artist_id, body) "
                    "VALUES (10, 20, 'kept')"))
    db.execute(text("DROP TABLE venue_artist_bans"))
    db.commit()
    entries, failed = val.timeline(db, e["venue"], e["artist"])
    assert any(x["body"] == "kept" for x in entries), "one broken source emptied the record"
    assert "bans" in failed, (
        "a source that could not be read must be REPORTED, or the screen "
        "shows nine tenths of a reliability record as if it were all of it")


# ── the call sites, read out of the AST ─────────────────────────────────
def _calls_to(path, name):
    tree = ast.parse(io.open(path, encoding="utf-8").read())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        fname = getattr(f, "id", None) or getattr(f, "attr", None)
        if fname in name:
            out.append(node)
    return out


# Every door that takes an artist off a night. Named rather than discovered,
# so a sixth one has to be added here deliberately -- the roster IS the test.
CANCEL_SITES = {
    "backend/routes/gigs.py": 4,        # cancel_gig x2, cancel_slot, delete_gig_with_slots
    "backend/routes/contracts.py": 1,   # the contract-hold lapse
}


def test_every_cancellation_site_says_which_side_ended_it():
    """Asked per CALL SITE, not per file and not per function.

    Three of these sit in functions that already name `cancelled_by` for the
    emails, so a grep of the enclosing function passes with the argument
    deleted -- which is the mutation that matters, since the recorder's own
    default is None and None prints the neutral line. That is a silent
    downgrade: no error, no empty screen, just a record that stops saying
    who let whom down.
    """
    total = 0
    for path, expected in CANCEL_SITES.items():
        calls = _calls_to(path, {"_record_artist_cancellation", "_rac"})
        assert len(calls) == expected, (
            f"{path}: found {len(calls)} cancellation-recorder calls, expected "
            f"{expected}. A new door onto this table needs its attribution and "
            f"a line in CANCEL_SITES.")
        for c in calls:
            kw = {k.arg for k in c.keywords}
            assert "cancelled_by" in kw, (
                f"{path}:{c.lineno} records a cancellation without saying which "
                f"side ended it, so the venue's notes screen will print "
                f"{val.UNATTRIBUTED_CANCEL!r} for a night somebody really did "
                f"walk away from")
            total += 1
    assert total == sum(CANCEL_SITES.values())


def test_the_recorder_refuses_a_value_it_cannot_word():
    """The three it understands, and nothing else. A typo'd attribution that
    fell through would reach the screen as an unworded branch."""
    import backend.routes.gigs as g
    src = io.open("backend/routes/gigs.py", encoding="utf-8").read()
    fn = ast.parse(src)
    target = next(n for n in ast.walk(fn)
                  if isinstance(n, ast.FunctionDef)
                  and n.name == "_record_artist_cancellation")
    body = ast.get_source_segment(src, target) or ""
    assert '("artist", "venue", "expired", None)' in body, (
        "the recorder no longer whitelists exactly the values "
        "venue_artist_log can word")
    assert hasattr(g._record_artist_cancellation, "__call__")


def test_the_notes_table_does_not_block_a_gig_delete():
    """`venue_artist_notes` carries no `gig_id` on purpose. Nine tables FK to
    `gigs` with ON DELETE NO ACTION and any surviving row in one of them is a
    failed delete the venue sees as a raw IntegrityError; a notes table about
    an ACT has no business joining them."""
    import backend.db as bdb
    src = io.open(bdb.__file__.replace(".pyc", ".py"), encoding="utf-8").read()
    start = src.index("CREATE TABLE IF NOT EXISTS venue_artist_notes")
    decl = src[start:src.index('"""', start)]
    assert "gig_id" not in decl, decl
    assert "REFERENCES gigs" not in decl, decl


# ── the one link on this screen that could be dead ──────────────────────
def test_the_view_gig_link_is_gated_on_the_opener_finding_it():
    """`showGigDetails` searches `this.artists[].gigs`, which the roster feed
    fills with UPCOMING BOOKED gigs only -- so on a past or cancelled night
    it console.warns and returns, which on screen is a link that does nothing
    when pressed. This record is mostly past nights, so that would have been
    the COMMON case, and a dead button is the failure where the user presses
    again because nothing visibly changed.

    Pinned as source rather than behavior because jsdom is not loaded for
    this suite and the property is which predicate guards the link; the
    guard reads the same array the opener does, so the two cannot disagree.
    """
    src = io.open("app/static/js/my-artists.js", encoding="utf-8").read()
    i = src.index("const gigLink =")
    window = src[i:i + 260]
    assert "_gigIsOnTheRoster" in window, (
        "the View gig link is drawn without asking whether showGigDetails can "
        "open it -- on a past night that is a link that does nothing")
    # And the guard must read the roster the opener reads, not a second copy.
    g = src.index("_gigIsOnTheRoster(gigId)")
    assert "this.artists" in src[g:g + 400], (
        "_gigIsOnTheRoster no longer reads the array showGigDetails searches, "
        "so the link and the opener can disagree")
