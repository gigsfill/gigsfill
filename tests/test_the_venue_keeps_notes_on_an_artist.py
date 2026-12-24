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
from fastapi import HTTPException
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


# ════════════════════════════════════════════════════════════════════════
# Edit and Delete on EVERY line, derived ones included
#
# 2026-12-22, the owner, on the Dec 2 line reading "Hey accept!!": *"just
# always have an Edit and Delete button even on the auto derived entries. I
# see a note on Dec 2 'Hey Accept!!' but user can't edit or delete it."*
#
# That line is `preferred_artists.request_note` -- the ACT's own words on its
# preferred request -- which is exactly why Edit cannot mean "rewrite the
# sentence". The two gestures therefore resolve differently per half, and the
# tests below pin WHICH, because both are plausible implementations of the
# same two words and only one of them keeps the record true.
# ════════════════════════════════════════════════════════════════════════

def _derived_entry(db, e, source="relationship"):
    entries, failed = val.timeline(db, e["venue"], e["artist"])
    assert failed == [], failed
    hit = [x for x in entries if x["source"] == source]
    assert hit, f"no {source} line to work with: {_titles(entries)}"
    return hit[0]


def test_every_line_carries_a_stable_handle(db):
    """Edit and Delete on a derived line both need to name it, and the name
    has to survive the next render -- a positional key would silently re-aim
    at whatever moved into that slot."""
    e = _seed(db)
    _gig(db, 101, "2026-11-10", "Past Night")
    db.execute(text("INSERT INTO gig_slots (gig_id, slot_number, artist_id, status) "
                    "VALUES (101, 1, 20, 'booked')"))
    db.execute(text("INSERT INTO gig_cancelled_artists (gig_id, artist_id, cancelled_by) "
                    "VALUES (101, 20, 'artist')"))
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status, request_note) "
                    "VALUES (7, 10, 20, 'pending', 'Hey accept!!')"))
    db.execute(text("INSERT INTO artist_reviews "
                    "(venue_id, artist_id, gig_id, reviewer_user_id, rating, review_text) "
                    "VALUES (10, 20, 101, 1, 5, 'Great band')"))
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, note_date, body) VALUES (10, 20, '2026-12-01', 'mine')"))
    db.commit()

    entries, failed = val.timeline(db, e["venue"], e["artist"])
    assert failed == [], failed
    assert entries, "nothing to key"
    missing = [x["title"] or x["source"] for x in entries if not x.get("key")]
    assert not missing, f"lines with no handle, so no Edit or Delete: {missing}"
    keys = [x["key"] for x in entries]
    assert len(keys) == len(set(keys)), f"two lines share a handle: {keys}"
    # The handle names the source ROW, so it survives a re-render.
    assert _derived_entry(db, e, "relationship")["key"] == "relationship:7"


def test_a_handle_is_the_row_id_not_the_position(db):
    """The same line keys the same way across two reads, and the key is not
    an index: inserting an older line must not re-aim an existing handle."""
    e = _seed(db)
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status) "
                    "VALUES (7, 10, 20, 'approved')"))
    db.commit()
    before = _derived_entry(db, e)["key"]
    # A line that sorts ABOVE it afterwards.
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, note_date, body) VALUES (10, 20, '2099-01-01', 'newer')"))
    db.commit()
    assert _derived_entry(db, e)["key"] == before, (
        "a derived line's handle moved when another line was added -- every "
        "hide and every attached note would now point at the wrong event")


def test_edit_on_a_derived_line_adds_to_it_and_never_rewrites_it(db):
    """The site's sentence is a FACT. The venue's words go under it.

    This is the half that keeps the record from contradicting the tables it
    is read from, and on the line that prompted the request it is also the
    difference between annotating the act's message and rewriting it.
    """
    e = _seed(db)
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status, request_note) "
                    "VALUES (7, 10, 20, 'pending', 'Hey accept!!')"))
    db.commit()
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, body, author_user_id, source_key) "
                    "VALUES (10, 20, 'Chased us for weeks.', 1, 'relationship:7')"))
    db.commit()

    row = _derived_entry(db, e)
    assert row["title"] == "They asked you for preferred status", (
        "the site's own sentence was rewritten by the venue's note")
    assert "Hey accept!!" in row["body"], (
        "the ACT's own words were replaced -- the venue would be editing "
        "something it never said")
    assert row["note_body"] == "Chased us for weeks."
    assert row["note_author"] == "Vic Manager"
    assert row["note_id"]


def test_a_note_attached_to_an_event_is_not_also_listed_on_its_own(db):
    """Or the venue's one comment appears twice: once under the event it is
    about and once as a free-standing note with no context."""
    e = _seed(db)
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status) "
                    "VALUES (7, 10, 20, 'approved')"))
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, body, source_key) "
                    "VALUES (10, 20, 'Chased us.', 'relationship:7')"))
    db.commit()
    entries, _ = val.timeline(db, e["venue"], e["artist"])
    standalone = [x for x in entries
                  if x["source"] == "note" and x.get("body") == "Chased us."]
    assert not standalone, "the attached note is listed twice"
    assert _derived_entry(db, e)["note_body"] == "Chased us."


def test_a_note_outlives_the_event_it_was_attached_to(db):
    """The site's sentence can vanish with its row (the gig is deleted, the
    offer is swept). The venue TYPED this, so losing it silently is the one
    outcome a notepad may not have."""
    e = _seed(db)
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, body, source_key) "
                    "VALUES (10, 20, 'Worth keeping.', 'offer:999')"))
    db.commit()
    entries, failed = val.timeline(db, e["venue"], e["artist"])
    assert failed == [], failed
    kept = [x for x in entries if x.get("body") == "Worth keeping."]
    assert kept, "the venue's own words went with the row they were attached to"
    assert kept[0]["source"] == "note" and kept[0].get("note_id")


def test_delete_on_a_derived_line_hides_the_line_and_keeps_the_event(db):
    """It cannot delete the thing it describes: the night really was
    cancelled, and dropping the booking row would take the gig, its contract
    and its money with it."""
    e = _seed(db)
    _gig(db, 101, "2026-11-10", "Past Night")
    db.execute(text("INSERT INTO gig_cancelled_artists (id, gig_id, artist_id, cancelled_by) "
                    "VALUES (3, 101, 20, 'artist')"))
    db.commit()

    row = _derived_entry(db, e, "cancellation")
    assert row["key"] == "cancellation:3"
    db.execute(text("INSERT INTO venue_artist_log_hides "
                    "(venue_id, artist_id, source_key) VALUES (10, 20, 'cancellation:3')"))
    db.commit()

    entries, failed = val.timeline(db, e["venue"], e["artist"])
    assert failed == [], failed
    hit = [x for x in entries if x["key"] == "cancellation:3"]
    assert hit, "the hidden line was dropped, so nothing can offer it back"
    assert hit[0]["hidden"] is True, "the line is not marked hidden"
    # And the event itself is untouched.
    assert db.execute(text("SELECT COUNT(*) FROM gig_cancelled_artists")).scalar() == 1
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = 101")).scalar() == 1


def test_a_hide_is_scoped_to_the_one_pair(db):
    """Another venue's copy of the record is not this venue's to edit."""
    e = _seed(db)
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, city, state) "
                    "VALUES (11, 1, 'Other Room', 'Topeka', 'KS')"))
    _gig(db, 101, "2026-11-10", "Past Night")
    db.execute(text("INSERT INTO gigs (id, venue_id, date, title, status) "
                    "VALUES (102, 11, '2026-11-11', 'Theirs', 'open')"))
    db.execute(text("INSERT INTO gig_cancelled_artists (id, gig_id, artist_id, cancelled_by) "
                    "VALUES (3, 101, 20, 'artist')"))
    db.execute(text("INSERT INTO gig_cancelled_artists (id, gig_id, artist_id, cancelled_by) "
                    "VALUES (4, 102, 20, 'artist')"))
    db.execute(text("INSERT INTO venue_artist_log_hides "
                    "(venue_id, artist_id, source_key) VALUES (10, 20, 'cancellation:3')"))
    db.commit()
    other, _ = val.timeline(db, 11, e["artist"])
    assert not any(x.get("hidden") for x in other), (
        "one venue's hide reached another venue's record")


def test_an_unreadable_hide_list_shows_the_record_rather_than_hiding_it(db):
    """A failed read must not blank the screen, and must SAY so -- quietly
    serving nine tenths of a reliability record reads as "nothing
    happened"."""
    e = _seed(db)
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status) "
                    "VALUES (7, 10, 20, 'approved')"))
    db.commit()
    db.execute(text("DROP TABLE venue_artist_log_hides"))
    db.commit()
    entries, failed = val.timeline(db, e["venue"], e["artist"])
    assert "hidden" in failed, f"a broken hide list was not reported: {failed}"
    assert any(x["source"] == "relationship" for x in entries), (
        "the record emptied because the hide list could not be read")


def test_a_broken_annotation_read_costs_the_notes_and_not_the_record(db):
    e = _seed(db)
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status) "
                    "VALUES (7, 10, 20, 'approved')"))
    db.commit()
    real = val._attached_notes

    def boom(*a, **k):
        raise RuntimeError("no")
    val._attached_notes = boom
    try:
        entries, failed = val.timeline(db, e["venue"], e["artist"])
    finally:
        val._attached_notes = real
    assert "notes_on_events" in failed, failed
    assert any(x["source"] == "relationship" for x in entries)


def test_only_one_note_can_attach_to_one_line(db):
    """Edit re-opens the same note rather than stacking another under the
    event. Without the constraint the route's race handler has nothing to
    catch and a double press leaves two comments on one line."""
    import sqlalchemy.exc
    e = _seed(db)
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, body, source_key) "
                    "VALUES (10, 20, 'first', 'relationship:7')"))
    db.commit()
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        db.execute(text("INSERT INTO venue_artist_notes "
                        "(venue_id, artist_id, body, source_key) "
                        "VALUES (10, 20, 'second', 'relationship:7')"))
        db.commit()
    db.rollback()
    # ...while free-standing notes stay unlimited: that is the log.
    for b in ("a", "b", "c"):
        db.execute(text("INSERT INTO venue_artist_notes "
                        "(venue_id, artist_id, body) VALUES (10, 20, :b)"), {"b": b})
    db.commit()
    assert db.execute(text("SELECT COUNT(*) FROM venue_artist_notes "
                           "WHERE source_key IS NULL")).scalar() == 3


# ── the four doors, driven for real ──────────────────────────────────────
class _FakeUser:
    def __init__(self, uid=1):
        self.id = uid


class _FakeReq:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def _log_api(db, e, uid=1):
    import backend.routes.preferred_artists as pa
    return pa.get_venue_artist_log(e["venue"], e["artist"],
                                   user=_FakeUser(uid), db=db)


def _note_api(db, e, body, source_key=None, uid=1):
    import asyncio
    import backend.routes.preferred_artists as pa
    payload = {"body": body}
    if source_key:
        payload["source_key"] = source_key
    return asyncio.run(pa.add_venue_artist_note(
        e["venue"], e["artist"], _FakeReq(payload), user=_FakeUser(uid), db=db))


def _hide_api(db, e, source_key, uid=1):
    import asyncio
    import backend.routes.preferred_artists as pa
    return asyncio.run(pa.hide_venue_artist_log_entry(
        e["venue"], e["artist"], _FakeReq({"source_key": source_key}),
        user=_FakeUser(uid), db=db))


def _unhide_api(db, e, source_key, uid=1):
    import asyncio
    import backend.routes.preferred_artists as pa
    return asyncio.run(pa.unhide_venue_artist_log_entry(
        e["venue"], e["artist"], _FakeReq({"source_key": source_key}),
        user=_FakeUser(uid), db=db))


def _relationship_fixture(db):
    e = _seed(db)
    db.execute(text("INSERT INTO preferred_artists (id, venue_id, artist_id, status, request_note) "
                    "VALUES (7, 10, 20, 'pending', 'Hey accept!!')"))
    db.commit()
    return e


def test_the_screen_is_handed_the_hidden_lines_and_their_count(db):
    """Withheld, they could not be offered back; and a count the screen
    cannot see is a count it cannot show, so a venue reading a short record
    would not know it is a short record."""
    e = _relationship_fixture(db)
    out = _log_api(db, e)
    assert out["hidden_count"] == 0 and out["hidden"] == []
    assert any(x["source"] == "relationship" for x in out["entries"])

    _hide_api(db, e, "relationship:7")
    out = _log_api(db, e)
    assert out["hidden_count"] == 1, out
    assert [x["key"] for x in out["hidden"]] == ["relationship:7"]
    assert not any(x["source"] == "relationship" for x in out["entries"]), (
        "a hidden line is still on the visible list")


def test_a_removed_line_comes_back(db):
    """Hiding must be reversible. A reliability record that can be pruned
    beyond recall becomes whatever the venue felt like keeping."""
    e = _relationship_fixture(db)
    _hide_api(db, e, "relationship:7")
    assert _log_api(db, e)["hidden_count"] == 1
    _unhide_api(db, e, "relationship:7")
    out = _log_api(db, e)
    assert out["hidden_count"] == 0
    assert any(x["source"] == "relationship" for x in out["entries"])


def test_hiding_twice_is_not_an_error(db):
    """Two presses, or a retry after a dropped response, must not 500."""
    e = _relationship_fixture(db)
    _hide_api(db, e, "relationship:7")
    _hide_api(db, e, "relationship:7")
    assert _log_api(db, e)["hidden_count"] == 1


def test_the_hide_door_refuses_the_venues_own_note(db):
    """A typed note has a real row and a real Delete. Hiding it instead would
    leave the venue's own words on the screen with no way to edit them."""
    e = _seed(db)
    db.execute(text("INSERT INTO venue_artist_notes "
                    "(venue_id, artist_id, body) VALUES (10, 20, 'mine')"))
    db.commit()
    key = [x for x in _log_api(db, e)["entries"] if x["source"] == "note"][0]["key"]
    with pytest.raises(HTTPException) as ex:
        _hide_api(db, e, key)
    assert ex.value.status_code == 400


def test_the_hide_door_refuses_an_unnamed_line(db):
    e = _relationship_fixture(db)
    for bad in ("", "   "):
        with pytest.raises(HTTPException) as ex:
            _hide_api(db, e, bad)
        assert ex.value.status_code == 400


def test_pressing_edit_twice_edits_the_one_note(db):
    """The route UPDATEs before it INSERTs, so a second Edit re-opens the
    same note rather than stacking another under the event -- and a double
    click does not 500 against the unique index."""
    e = _relationship_fixture(db)
    _note_api(db, e, "First thought.", source_key="relationship:7")
    _note_api(db, e, "Second thought.", source_key="relationship:7")
    assert db.execute(text("SELECT COUNT(*) FROM venue_artist_notes "
                           "WHERE source_key = 'relationship:7'")).scalar() == 1
    row = [x for x in _log_api(db, e)["entries"]
           if x["source"] == "relationship"][0]
    assert row["note_body"] == "Second thought."
    assert row["title"] == "They asked you for preferred status", (
        "the site's own sentence was overwritten by the venue's note")


def test_the_count_beside_the_link_counts_attached_notes_too(db):
    """It promises "your writing about this act", and a note on an event is
    writing about this act -- a count that skipped them would read as zero
    for a venue whose notes are all annotations."""
    e = _relationship_fixture(db)
    assert _log_api(db, e)["note_count"] == 0
    _note_api(db, e, "Chased us for weeks.", source_key="relationship:7")
    assert _log_api(db, e)["note_count"] == 1
    _note_api(db, e, "Free-standing.")
    assert _log_api(db, e)["note_count"] == 2


def test_a_note_cannot_be_attached_to_another_venues_line(db):
    """The write is scoped to the pair in the row it inserts, so a guessed
    key writes into this venue's own record and reaches nobody else's."""
    e = _relationship_fixture(db)
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, city, state) "
                    "VALUES (11, 1, 'Other Room', 'Topeka', 'KS')"))
    db.commit()
    _note_api(db, e, "mine", source_key="relationship:999")
    assert db.execute(text("SELECT venue_id FROM venue_artist_notes "
                           "WHERE source_key = 'relationship:999'")).scalar() == 10
    other, _ = val.timeline(db, 11, e["artist"])
    assert not any(x.get("note_body") for x in other)


# ── the screen draws both, on every line ────────────────────────────────
def test_every_line_on_the_screen_draws_edit_and_delete():
    """The reported bug: *"I see a note on Dec 2 'Hey Accept!!' but user can't
    edit or delete it."* The controls used to be gated on
    `isNote && e.source === 'note'`, so every automatic line had neither.

    Pinned as source because jsdom is not loaded for this suite; the property
    is that the actions block has no `source`-based gate left on it, and that
    the derived arm reaches the HIDE door rather than deleting anything.
    """
    src = io.open("app/static/js/my-artists.js", encoding="utf-8").read()
    i = src.index("let actions = '';")
    block = src[i:i + 1900]
    assert ">Edit<" in block and ">Delete<" in block, (
        "the row no longer draws both controls")
    assert "isHidden" in block and ">Restore<" in block, (
        "a removed line must offer Restore instead, not Edit on a line "
        "nothing can see")
    assert "hideArtistLogEntry" in block, (
        "Delete on a derived line no longer reaches the hide door")
    assert "e.source === 'note'" in block and "e.source === 'gig_note'" in block, (
        "the three Delete shapes collapsed -- a derived line would reach a "
        "note endpoint, or a real note would be hidden instead of deleted")

    # THE property, and the one a "does it mention Edit?" assertion cannot
    # see: what DECIDES whether the pair is drawn. Restoring the reported
    # bug means putting `e.source` back on this condition, and the words
    # `e.source === 'note'` are legitimately three lines below it picking
    # which Delete to call -- so a mutation gating the whole block survives
    # any assertion that merely searches the block for them. It survived the
    # first draft of this test for exactly that reason.
    j = block.index("} else if (")
    gate = block[j:block.index("{", j)]
    for forbidden in ("source", "kind", "isNote"):
        assert forbidden not in gate, (
            f"the Edit/Delete pair is gated on `{forbidden}` ({gate.strip()}), "
            "so some kind of line has neither again -- which is the reported "
            "bug: *\"I see a note on Dec 2 'Hey Accept!!' but user can't edit "
            "or delete it\"*")
    assert "key" in gate, (
        "the pair is drawn without checking the line has a handle, so Edit "
        "would post an empty key and Delete would hide nothing")


def test_delete_on_a_derived_line_never_calls_a_destructive_endpoint():
    """There is no source row it would be safe to remove. The one DELETE this
    screen issues against a gig is the venue's own per-night NOTE."""
    src = io.open("app/static/js/my-artists.js", encoding="utf-8").read()
    i = src.index("hideArtistLogEntry(key) {")
    body = src[i:i + 2600]
    assert "/log/hide" in body, "the hide handler does not call the hide door"
    assert "method: 'POST'" in body
    assert "method: 'DELETE'" not in body, (
        "Delete on a derived line issues a DELETE -- the night really was "
        "cancelled and the booking row is not this screen's to remove")


def test_edit_on_a_derived_line_posts_a_note_rather_than_rewriting_the_line():
    src = io.open("app/static/js/my-artists.js", encoding="utf-8").read()
    i = src.index("async saveArtistEntryNote(key) {")
    body = src[i:i + 1800]
    assert "source_key: sk" in body, (
        "the annotation is not attached to its line, so it would appear as a "
        "free-standing note with no context")
    assert "/notes" in body and "method: 'POST'" in body


def test_the_cache_buster_moved_with_the_file():
    """A fix in this file is not live until the page's ?v= moves; a stale
    copy has none of these handlers and every Edit is a dead button.

    A FLOOR, not an equality. The first version pinned `?v=26` exactly,
    so it went red on a correct bump -- which is the assertion pointing
    the wrong way: it fails when somebody does the right thing and passes
    for ever once they stop. 26 is the version in force when this feature
    shipped, and the page must be asking for that or newer."""
    import re as _re
    SHIPPED_AT = 26
    html = io.open("app/venue-create-gigs.html", encoding="utf-8").read()
    m = _re.search(r"my-artists\.js\?v=(\d+)", html)
    assert m, "venue-create-gigs.html no longer loads my-artists.js with a ?v="
    assert int(m.group(1)) >= SHIPPED_AT, (
        f"my-artists.js is at ?v={m.group(1)}, older than the {SHIPPED_AT} "
        "this feature shipped with -- a stale copy has none of these handlers")
