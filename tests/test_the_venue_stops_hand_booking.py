"""The venue stops hand-booking, and the acts waiting on it are told.

2026-11-23, the owner, asked what should happen to availability already
on file when `booking_mode` goes back to `artist_books`: *"3, yes that
sounds good"* -- to the middle answer, keep the rows AND tell the
artists.

What was happening before. Flipping the mode did nothing to the rows at
all. The Line-up tab is mode-specific, so it simply disappeared, taking
with it the only screen that can answer an availability -- while the
dates became directly bookable. Three consequences, none visible from
either side:

  * an act that raised a hand sat waiting on an answer that could never
    come;
  * a pick the venue had already made went inert, and invisible;
  * a stranger could book the night out from under that pick.

Why the rows stay. It is what makes a mis-flip costless: flip back and
the whole list is exactly where it was, which is the half of the old
behavior worth keeping. Deleting them would turn a wrong click into
work the venue has to redo by asking everybody again.

Why the email is not optional. "Keep the rows" on its own leaves an act
waiting forever on a venue that is no longer listening. The message is
not an apology, it is an instruction -- the date is now theirs to book
-- which turns the worst outcome of the flip into the best one
available.
"""
import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl


@pytest.fixture
def aztec(db):
    """A `venue_books` venue, two published future gigs, three acts who
    said yes. The same shape `tests/test_venue_lineup.py` uses."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (300, 'Az', 'Owner', 'az@t.test', 'h'),
               (301, 'Head', 'Liner', 'head@t.test', 'h'),
               (302, 'Op', 'Ener',   'open@t.test', 'h'),
               (303, 'Dee', 'Jay',   'dj@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (900, 300, 'The Aztec Shawnee Theater', 'Shawnee', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (310, 301, 'Headline Act', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (311, 302, 'Opening Act',  'Shawnee', 'OK', 'Live Band',
             'Duo,Trio', 'Rock'),
            (312, 303, 'DJ Nobody',    'Shawnee', 'OK', 'DJ', NULL, NULL)"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title) VALUES
            (900, 900, '2099-06-01', '20:00', '23:00', 400, 'open',
             'Live Band', 1, 0, 'Saturday Night'),
            (901, 900, '2099-06-08', '20:00', '23:00', 400, 'open',
             'Live Band', 1, 0, 'Next Saturday')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES
            (950, 900, 1, '20:00', '21:00', 150, 'open', 'Live Band',
             'Duo,Trio', 'Rock'),
            (951, 900, 2, '21:30', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock'),
            (952, 901, 1, '20:00', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (960, 900, 310, 'availability', 0),
               (961, 900, 311, 'availability', 0),
               (962, 900, 312, 'availability', 0),
               (963, 901, 310, 'availability', 0)"""))
    db.commit()
    return {"venue": 900, "gig": 900, "gig2": 901,
            "head": 310, "open": 311, "dj": 312,
            "slot_open": 950, "slot_head": 951, "slot2": 952}


@pytest.fixture
def no_transport(monkeypatch):
    """Capture the dispatch instead of mailing.

    Patched at `gig_hold._dispatch_template`, which is where the sender
    imports it from, so the assertion is about the real call and not a
    seam built for the test. Also the standing rule in this project: a
    test never mails a real address.
    """
    calls = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(
        gh, "_dispatch_template",
        # `**k`, never a fixed signature: `_dispatch_template` grew a
        # `venue_id=` keyword on 2026-12-04 (the demo-venue delivery
        # guard), and a positional stub raises TypeError that the sender
        # swallows as a send failure -- so the test reports "nothing was
        # sent" about working code. CLAUDE.md names this exact trap.
        lambda db_, **k: calls.append(
            {"to": k["to_email"], "key": k["template_key"],
             "vars": k["vars"], "venue_id": k.get("venue_id")}))
    return calls


# ── what is outstanding ─────────────────────────────────────────────────

def test_the_impact_counts_dates_acts_and_picks(db, aztec):
    out = vl.mode_flip_impact(db, aztec["venue"])
    assert out["act_count"] == 3, out
    assert out["date_count"] == 2, out
    assert out["picked_count"] == 0, out
    assert [a["artist_name"] for a in out["acts"]] == [
        "DJ Nobody", "Headline Act", "Opening Act"], out["acts"]
    # The headliner raised a hand on both nights; the others on one.
    by = {a["artist_name"]: a["date_count"] for a in out["acts"]}
    assert by == {"Headline Act": 2, "Opening Act": 1, "DJ Nobody": 1}, by


def test_a_pick_is_counted_separately(db, aztec):
    """The venue had decided, and no offer has gone out -- which is the
    case where flipping silently costs the most, because the decision
    itself becomes invisible."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    out = vl.mode_flip_impact(db, aztec["venue"])
    assert out["picked_count"] == 1, out
    head = [a for a in out["acts"] if a["artist_id"] == aztec["head"]][0]
    assert head["picked_count"] == 1, head


def test_an_artist_books_venue_has_nothing_outstanding(db, aztec):
    """Asked in either mode, because the toggle calls it before deciding
    whether to say anything. Answering zeros rather than refusing is
    what lets the confirm stay silent when there is nothing to say."""
    db.execute(text("DELETE FROM gig_waitlist"))
    db.commit()
    out = vl.mode_flip_impact(db, aztec["venue"])
    assert out["act_count"] == 0 and out["date_count"] == 0, out


@pytest.mark.parametrize("sql,why", [
    ("UPDATE gigs SET date = '2000-01-01'", "a past date"),
    ("UPDATE gigs SET status = 'cancelled'", "a cancelled night"),
    ("UPDATE gigs SET status = 'booked'", "a night already filled"),
    ("UPDATE gigs SET is_draft = 1", "an unpublished night"),
    ("UPDATE gig_waitlist SET source = 'hold'", "a live offer"),
    ("UPDATE gig_waitlist SET offer_declined = 1", "a declined row"),
    ("UPDATE artists SET deleted_at = '2020-01-01'", "a deleted act"),
])
def test_what_does_not_count(db, aztec, sql, why):
    """Each exclusion earns its place:

    a past date is nobody's problem, a cancelled night is the
    cancellation email's business, a booked one is filled, an act cannot
    have raised a hand on a draft it could not see, and a row that has
    become a `'hold'` is a live offer the act has ALREADY been emailed
    about -- the mode changing underneath it does not un-send that.
    """
    db.execute(text(sql))
    db.commit()
    out = vl.mode_flip_impact(db, aztec["venue"])
    assert out["act_count"] == 0, "%s still counted: %s" % (why, out)


def test_another_venues_rows_do_not_count(db, aztec):
    """Scoped by `gigs.venue_id`, so one venue's flip cannot mail
    another venue's roster."""
    db.execute(text("""INSERT INTO users (id,first_name,last_name,email,
                         password_hash)
        VALUES (304,'Else','Where','ew@t.test','h')"""))
    db.execute(text("""INSERT INTO venues (id,user_id,venue_name,city,state,
                         booking_mode) VALUES
        (901,304,'Somewhere Else','Shawnee','OK','venue_books')"""))
    db.execute(text("""INSERT INTO gigs (id,venue_id,date,start_time,
                         end_time,pay,status,artist_type,is_draft)
        VALUES (902,901,'2099-07-07','20:00','23:00',300,'open',
                'Live Band',0)"""))
    db.execute(text("""INSERT INTO gig_waitlist (id,gig_id,artist_id,source,
                         position) VALUES (964,902,310,'availability',0)"""))
    db.commit()
    out = vl.mode_flip_impact(db, aztec["venue"])
    assert out["date_count"] == 2, out
    # Positive control: the other venue's own answer sees its own row.
    other = vl.mode_flip_impact(db, 901)
    assert other["date_count"] == 1, other


# ── the notice ──────────────────────────────────────────────────────────

def test_every_waiting_act_is_told_once(db, aztec, no_transport):
    out = vl.notify_mode_flip(db, aztec["venue"])
    assert out["notified"] == 3, out
    assert {c["key"] for c in no_transport} == {
        "venue_now_takes_direct_bookings"}, no_transport
    assert sorted(c["to"] for c in no_transport) == [
        "dj@t.test", "head@t.test", "open@t.test"], no_transport


def test_one_email_per_act_not_per_night(db, aztec, no_transport):
    """The headliner is free on both nights and gets one email listing
    both -- the same shape as the multi-date ask, for the same reason:
    two emails about one decision read as a bug."""
    vl.notify_mode_flip(db, aztec["venue"])
    head = [c for c in no_transport if c["to"] == "head@t.test"]
    assert len(head) == 1, head
    assert head[0]["vars"]["date_count"] == "2", head[0]["vars"]
    assert head[0]["vars"]["date_word"] == "dates"
    assert head[0]["vars"]["dates_table_rows"].count("<tr>") == 2


def test_the_rows_are_not_deleted(db, aztec, no_transport):
    """The half of the old behavior worth keeping: flipping the mode is
    reversible with no data loss, so a wrong click costs nothing."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.notify_mode_flip(db, aztec["venue"])
    n = db.execute(text("SELECT COUNT(*) FROM gig_waitlist "
                        "WHERE source = 'availability'")).scalar()
    assert n == 4, n
    picked = db.execute(text("SELECT picked_at, picked_slot_id "
                             "FROM gig_waitlist WHERE id = 960")).mappings(
                             ).first()
    assert picked["picked_at"], "the pick was cleared"
    assert int(picked["picked_slot_id"]) == aztec["slot_head"]


def test_a_second_flip_in_the_same_day_says_nothing_twice(db, aztec,
                                                          no_transport):
    """Claimed per (gig, artist), so a venue flip-flopping does not mail
    the same act twice about the same night."""
    vl.notify_mode_flip(db, aztec["venue"])
    first = len(no_transport)
    again = vl.notify_mode_flip(db, aztec["venue"])
    assert again["notified"] == 0, again
    assert len(no_transport) == first, no_transport[first:]


def test_the_claim_does_not_eat_the_ask_cooldown(db, aztec, no_transport):
    """Its own key prefix. A venue that asked everybody this morning and
    flips this afternoon must still be able to tell them -- the flip
    notice must not be suppressed by an unrelated cooldown.

    **Every** (gig, artist) pair is claimed for the ask first, not one.
    The first version of this test claimed a single pair and the mutant
    survived it: the headliner is free on two nights, so one blocked
    claim still left it with a second night to be told about, and the
    count came out right for the wrong reason.
    """
    for gid, aid in ((aztec["gig"], aztec["head"]),
                     (aztec["gig2"], aztec["head"]),
                     (aztec["gig"], aztec["open"]),
                     (aztec["gig"], aztec["dj"])):
        assert vl._claim_nudge(db, aztec["venue"], gid, aid), (gid, aid)
    db.commit()
    out = vl.notify_mode_flip(db, aztec["venue"])
    assert out["notified"] == 3, out
    # ...and the other way: the flip claim has not released the ask's.
    assert not vl._claim_nudge(db, aztec["venue"], aztec["gig"],
                               aztec["head"]), (
        "the ask cooldown was released by the flip notice")


def test_a_banned_act_is_not_told(db, aztec, no_transport):
    """Nothing is owed to somebody the venue has banned, and mailing
    them would reopen a conversation the venue closed."""
    from tests.conftest import create_real_table
    create_real_table(db, "venue_artist_bans")
    db.execute(text("""INSERT INTO venue_artist_bans (venue_id,artist_id)
        VALUES (:v,:a)"""), {"v": aztec["venue"], "a": aztec["dj"]})
    db.commit()
    out = vl.notify_mode_flip(db, aztec["venue"])
    assert out["notified"] == 2, out
    assert "dj@t.test" not in [c["to"] for c in no_transport]


def test_nobody_waiting_sends_nothing(db, aztec, no_transport):
    db.execute(text("DELETE FROM gig_waitlist"))
    db.commit()
    out = vl.notify_mode_flip(db, aztec["venue"])
    assert out["notified"] == 0 and no_transport == []


def test_a_send_failure_does_not_lose_the_others(db, aztec, monkeypatch):
    """One act's bad address is not a reason the other two hear nothing
    -- the per-iteration-handler rule this codebase applies to any loop
    that matters (CLAUDE.md's payout loop, same shape)."""
    import backend.services.gig_hold as gh
    seen = []

    def _boom(db_, **k):
        # `**k`: `venue_id=` arrived on 2026-12-04 (the demo guard).
        to_email = k["to_email"]
        if to_email == "head@t.test":
            raise RuntimeError("smtp said no")
        seen.append(to_email)

    monkeypatch.setattr(gh, "_dispatch_template", _boom)
    out = vl.notify_mode_flip(db, aztec["venue"])
    assert out["notified"] == 2, out
    assert sorted(seen) == ["dj@t.test", "open@t.test"], seen
    assert any(f["artist_id"] == aztec["head"] for f in out["failed"]), out


def test_the_notice_never_raises_into_the_save(db, aztec, monkeypatch):
    """It runs after the venue's save has committed, so raising here
    would tell them the save did not happen."""
    monkeypatch.setattr(vl, "mode_flip_impact",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("boom")))
    out = vl.notify_mode_flip(db, aztec["venue"])
    assert out["notified"] == 0 and "error" in out, out


# ── the variables, against what the template declares ───────────────────

def test_every_variable_the_template_names_is_supplied(db, aztec,
                                                       no_transport):
    """A variable the sender does not supply mails as a literal
    `{{tag}}`; one the sender supplies that the body never names is a
    `TEMPLATE_VARS` hint telling admin to use something inert. Both
    directions, read off the real template."""
    import re
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES["venue_now_takes_direct_bookings"]
    declared = set(re.findall(r"{{(\w+)}}", tpl["subject"] + tpl["body"]))
    vl.notify_mode_flip(db, aztec["venue"])
    assert no_transport, "nothing was sent, so nothing was checked"
    supplied = set(no_transport[0]["vars"])
    assert declared - supplied == set(), (
        "the body names variables the sender never supplies: %s"
        % sorted(declared - supplied))
    assert supplied - declared == set(), (
        "the sender supplies variables the body never names: %s"
        % sorted(supplied - declared))


def test_the_admin_dropdown_hint_matches_the_body():
    """The other half of the owner's rule: a template nothing can select
    is as broken as one that is not a template. The hint must name
    exactly what the body declares."""
    import pathlib
    import re
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES["venue_now_takes_direct_bookings"]
    declared = set(re.findall(r"{{(\w+)}}", tpl["subject"] + tpl["body"]))
    # REPOINTED 2026-12-16: the hand-written TEMPLATE_VARS map this read
    # is gone -- 25 of its 61 entries named a variable the body does not
    # have -- and the admin guide is DERIVED from the body, so
    # hint == body now holds for all 90 templates by construction. See
    # tests/test_the_admin_hint_is_the_body.py. What is kept here is the
    # per-template fact: this body still gives the guide something to show.
    assert declared, (
        "venue_now_takes_direct_bookings declares no variables, so the "
        "admin variables guide is hidden")


def test_the_email_tells_them_what_to_do(db, aztec, no_transport):
    """Not an apology. The one useful sentence is that the date is theirs
    to book, and each date carries its own link to the night."""
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["venue_now_takes_direct_bookings"]["body"]
    assert "book it" in body.lower()
    vl.notify_mode_flip(db, aztec["venue"])
    rows = no_transport[0]["vars"]["dates_table_rows"]
    assert "open_gig=" in rows, rows[:300]
    assert "Book this date" in rows


# ── the wiring ──────────────────────────────────────────────────────────

def _venues_fn(name):
    """One route function out of `routes/venues.py`, sliced to the next
    top-level definition. Not a fixed window: that idiom has broken
    three times in this repo on a comment added to the function."""
    import re
    src = open("backend/routes/venues.py", encoding="utf-8").read()
    m = re.search(r"^def %s\(" % re.escape(name), src, re.M)
    assert m, name
    at = m.start()
    nxt = re.search(r"^(@router|def )", src[at + 10:], re.M)
    return src[at: at + 10 + nxt.start()] if nxt else src[at:]


def test_the_save_path_fires_on_the_transition():
    fn = _venues_fn("update_venue")
    assert "notify_mode_flip(db, venue_id)" in fn, (
        "nothing tells the artists when the mode changes")
    assert "_prior_booking_mode" in fn, (
        "without the prior mode there is no transition to detect, so "
        "every save of any other preference would re-mail everybody")
    # Both sides normalized, or a venue stored as 'Venue_Books' reads as
    # having been artist-books all along and nobody is told. Against the
    # CONSTANTS, not the literals: `tests/test_booking_mode.py` refuses a
    # hand-written `== "venue_books"` anywhere outside that module, and
    # this test asserted the literal form until that guard caught it.
    assert '_bm_normalize(_prior_booking_mode) == _bm_mod.VENUE_BOOKS' in fn
    assert '_bm_normalize(_new_mode) == _bm_mod.ARTIST_BOOKS' in fn
    # A COMPARISON against the literal, not a mention of it: the comment
    # explaining why the constants are used says the words, and the
    # first version of this assertion flagged its own comment -- which
    # is how a guard gets muted rather than honoured.
    bare = [ln.strip() for ln in fn.split("\n")
            if not ln.lstrip().startswith("#")
            and ('== "venue_books"' in ln or "== 'venue_books'" in ln)]
    assert not bare, ("the mode is compared against a literal again: %s"
                      % bare)


def test_it_fires_after_the_commit():
    """The venue's save must stand on its own. Mailing inside the
    transaction means a transport problem rolls back a preference the
    venue already saw confirmed."""
    fn = _venues_fn("update_venue")
    assert fn.index("db.commit()") < fn.index("notify_mode_flip")


def test_turning_hand_booking_ON_tells_nobody():
    """One direction only. Switching INTO hand-booking creates no
    obligation to anybody -- there is nothing on file yet."""
    fn = _venues_fn("update_venue")
    i = fn.index("notify_mode_flip")
    block = fn[max(0, i - 1200):i]
    assert "VENUE_BOOKS" in block and "ARTIST_BOOKS" in block
    # PRIOR is the hand-booking one and NEW is the direct-booking one.
    # Reversed, this would mail the roster when the venue switched INTO
    # hand-booking -- before anybody had told it anything.
    assert block.index('_bm_normalize(_prior_booking_mode) == '
                       '_bm_mod.VENUE_BOOKS') \
        < block.index('_bm_normalize(_new_mode) == _bm_mod.ARTIST_BOOKS')


def test_an_unrelated_save_tells_nobody(db, aztec, no_transport):
    """End to end through the real endpoint: saving some other
    preference at a hand-booking venue must not mail its roster."""
    import types
    from starlette.requests import Request
    from backend.routes.venues import update_venue
    req = Request({"type": "http", "method": "PUT",
                   "path": "/api/venues/900", "headers": [],
                   "client": ("127.0.0.1", 0), "query_string": b""})
    update_venue.__wrapped__(
        900, {"notes_to_artists": "Load in through the back"}, req,
        user=types.SimpleNamespace(id=300), db=db)
    assert no_transport == [], no_transport
    mode = db.execute(text("SELECT booking_mode FROM venues WHERE id = 900")
                      ).scalar()
    assert mode == "venue_books", mode


def test_the_real_flip_through_the_endpoint_tells_them(db, aztec,
                                                       no_transport):
    """The positive control for the two tests above, and the only one
    that proves the hook is reachable rather than merely present."""
    import types
    from starlette.requests import Request
    from backend.routes.venues import update_venue
    req = Request({"type": "http", "method": "PUT",
                   "path": "/api/venues/900", "headers": [],
                   "client": ("127.0.0.1", 0), "query_string": b""})
    update_venue.__wrapped__(
        900, {"booking_mode": "artist_books"}, req,
        user=types.SimpleNamespace(id=300), db=db)
    assert sorted(c["to"] for c in no_transport) == [
        "dj@t.test", "head@t.test", "open@t.test"], no_transport
    assert db.execute(text("SELECT booking_mode FROM venues WHERE id = 900")
                      ).scalar() == "artist_books"


def test_the_endpoint_reads_the_same_function_the_sender_does():
    """So the confirmation the venue sees and the emails that go out
    cannot disagree about who is affected."""
    src = open("backend/routes/venue_lineup.py", encoding="utf-8").read()
    assert "lineup/mode-flip-impact" in src
    assert "vl.mode_flip_impact(db, venue_id)" in src
    assert 'out.pop("_targets", None)' in src, (
        "the raw rows must not go to the browser")


def test_the_toggle_asks_before_it_flips():
    """And only on the way out, and puts the tick back on cancel --
    leaving the box where they clicked would say "artists book
    themselves" about a venue that still hand-books."""
    import pathlib
    js = pathlib.Path("app/static/js/venue-create-gigs-init.js").read_text()
    i = js.index("async function saveVenueBookingMode()")
    fn = js[i:js.index("window.saveVenueBookingMode", i)]
    assert "if (!el.checked) {" in fn, "it asks in both directions"
    assert "_confirmLeavingHandBooking" in fn
    assert "el.checked = true;" in fn, "the tick is not restored on cancel"
    assert fn.index("_confirmLeavingHandBooking") < fn.index("method: 'PUT'"), (
        "it asks AFTER saving, which is not asking")


def test_the_dialog_says_nothing_when_nobody_is_waiting():
    """A confirmation that always fires trains the venue to click
    through it, which is how the one that mattered gets missed."""
    import pathlib
    js = pathlib.Path("app/static/js/venue-create-gigs-init.js").read_text()
    i = js.index("function _confirmLeavingHandBooking(")
    fn = js[i:js.index("\n}", i)]
    assert "if (!acts) return Promise.resolve(true);" in fn


def test_the_dialog_resolves_both_ways():
    """gf-modals keeps a dialog open for a handler that returns a
    promise, so a branch that never resolves reads as a dead button."""
    import pathlib
    js = pathlib.Path("app/static/js/venue-create-gigs-init.js").read_text()
    i = js.index("function _confirmLeavingHandBooking(")
    fn = js[i:js.index("\n}\n", i)]
    assert fn.count("resolve(true)") >= 2, "no fallback when showConfirm is absent"
    assert "resolve(false)" in fn
