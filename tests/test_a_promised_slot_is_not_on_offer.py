"""A slot with an offer out is not on offer to anybody else.

2026-12-02, the owner, with an offer out on a night at Aztec: *"clicking a
gig bubble, the Edit Gig shows the 'Offer Out'... and below, for other
artists, we still have the 'Offer Slot' and 'Ask' button. I don't think
these should be visible because we currently have an offer out! However,
the Ask button is just letting the artist know about this date and for
them to say if they are available or not. So, maybe we keep the Ask button
visible."*

The screen was the symptom; the gate was the bug. A slot with a live offer
out is `status='open'` -- acceptance is what books it -- so
`_list_open_hold_slots` reads it as free, and `pick`'s own clash check
could not see it either: that check filters `source = 'availability'` and
`finalize` flips a sent row to `source = 'hold'`. The same
`source='availability'` blindness CLAUDE.md records for the four screens
that read an offer out as *"nobody has answered"*, landing this time
somewhere it could MIS-SEND:

    pick A on slot 2  ->  finalize (row becomes 'hold')  ->  pick B on
    slot 2 (clash check sees nothing)  ->  finalize  ->  two live offers
    for one slot

whichever accepted first booked it, and the other met `offered_slots`'
*"the slot you were offered has already been filled"* -- about a slot the
venue had promised twice.

The split the owner asked for already had a name here.
`gf-lineup-row.askState`: *"canOffer is separate from kind on purpose:
Offer Slot is offered whether or not Ask is, because the two are refused
for different reasons."* `canOffer` reads `matching_slots`; `matches_a_slot`
and `can_nudge` read the unnarrowed list. So narrowing one field takes the
Offer Slot button and leaves Ask -- which is the honest pair, because
asking an act whether it is free that night is true however the night is
currently promised, and a decline is exactly when the venue needs the
answer.
"""
import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl


@pytest.fixture
def aztec(db):
    """A `venue_books` venue, a two-slot night, three acts in play.

    `head` and `other` both match slot 2 (Full Band / Rock) -- which is
    the whole point: the promise has to be what stops the second one
    being offered it, not a type mismatch, or every assertion below would
    pass for the wrong reason.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (400, 'Az', 'Owner', 'az2@t.test', 'h'),
               (401, 'Head', 'Liner', 'head2@t.test', 'h'),
               (402, 'Oth', 'Er', 'other2@t.test', 'h'),
               (403, 'Chase', 'Act', 'chase2@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (400, 400, 'The Aztec', 'Shawnee', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (410, 401, 'Headline Act', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (411, 402, 'Other Act',    'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (412, 403, 'Chase Act',    'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (400, 400, '2099-06-01', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'Saturday')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES
            (450, 400, 1, '20:00', '21:00', 150, 'open', 'Live Band',
             'Full Band', 'Rock'),
            (451, 400, 2, '21:30', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock')"""))
    # Two acts said they can play; the third is on the preferred list and
    # has NOT answered, so it lands in the chase list.
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (460, 400, 410, 'availability', 0),
               (461, 400, 411, 'availability', 0)"""))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (400, 410, 'approved'), (400, 411, 'approved'),
               (400, 412, 'approved')"""))
    db.commit()
    return {"venue": 400, "gig": 400, "head": 410, "other": 411,
            "chase": 412, "slot1": 450, "slot2": 451}


def _send(db, gig, artist, slot, window="+168 hours"):
    """Put a LIVE offer out on `slot`, the way `finalize` leaves one.

    Written rather than driven through `finalize` on purpose: what is
    under test is every reader of the resulting row, and staging the row
    directly is the only way to be sure a reader is not passing because
    `finalize` happened to refuse."""
    db.execute(text("""
        UPDATE gig_waitlist
           SET source = 'hold', picked_at = CURRENT_TIMESTAMP,
               picked_slot_id = :sid, finalized_at = CURRENT_TIMESTAMP,
               offer_sent = 1, offer_sent_at = datetime('now'),
               offer_expires_at = datetime('now', :win),
               offer_token = 'tok' || :aid
         WHERE gig_id = :gid AND artist_id = :aid"""),
        {"sid": slot, "gid": gig, "aid": artist, "win": window})
    db.commit()


def _ids(slots):
    return sorted(int(s["slot_id"]) for s in slots)


def _row(rows, artist_id):
    for r in rows:
        if int(r["artist_id"]) == int(artist_id):
            return r
    return None


# ── the helper itself ───────────────────────────────────────────────────

def test_a_live_offer_promises_its_slot(db, aztec):
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    assert vl.promised_slot_ids(db, aztec["gig"]) == {aztec["slot2"]}


def test_the_act_holding_it_is_never_told_its_own_slot_is_taken(db, aztec):
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    assert vl.promised_slot_ids(
        db, aztec["gig"], exclude_artist_id=aztec["head"]) == set()


def test_an_answered_offer_promises_nothing(db, aztec):
    """A decline frees the slot immediately -- that is the state the venue
    is waiting for, and holding the slot shut after it would be the
    feature failing in the expensive direction."""
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    assert vl.promised_slot_ids(db, aztec["gig"]) == set()


def test_an_expired_offer_promises_nothing(db, aztec):
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"],
          window="-5 hours")
    assert vl.promised_slot_ids(db, aztec["gig"]) == set()


def test_a_rotation_hold_promises_no_particular_slot(db, aztec):
    """`picked_slot_id IS NULL` on a `source='hold'` row is the OTHER kind
    of row -- "you are next, choose a slot" -- and it reserves nothing
    here. That night is held shut by `hold_status` instead, and narrowing
    on it would break the one thing the rotation needs."""
    db.execute(text("""
        UPDATE gig_waitlist
           SET source = 'hold', offer_sent = 1,
               offer_sent_at = datetime('now'),
               offer_expires_at = datetime('now', '+24 hours'),
               picked_slot_id = NULL
         WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    assert vl.promised_slot_ids(db, aztec["gig"]) == set()


def test_it_falls_open_when_it_cannot_read(db, aztec, monkeypatch):
    """A read failure must not empty every row's offerable list at once --
    that renders as "nothing fits this act" on the whole panel. `pick`
    asks again at click time, so falling open here costs a 409 and
    falling closed costs the venue its board."""
    monkeypatch.setattr(vl, "offers_for_gig",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert vl.promised_slot_ids(db, aztec["gig"]) == set()


# ── the roster feed: Pick ───────────────────────────────────────────────

def test_the_roster_stops_offering_a_promised_slot(db, aztec):
    before = _row(vl.roster_for_gig(db, aztec["gig"]), aztec["other"])
    assert _ids(before["matching_slots"]) == [aztec["slot1"], aztec["slot2"]]
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    after = _row(vl.roster_for_gig(db, aztec["gig"]), aztec["other"])
    assert _ids(after["matching_slots"]) == [aztec["slot1"]], (
        "the other act is still offered the slot that is already out")


def test_a_roster_act_with_nothing_left_says_why(db, aztec):
    """Same empty list, two opposite sentences. "No matching slot" about a
    night this act fits perfectly sends the venue to check the act's
    profile for a fault that is not there."""
    db.execute(text("UPDATE gig_slots SET status = 'booked' WHERE id = :s"),
               {"s": aztec["slot1"]})
    db.commit()
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    r = _row(vl.roster_for_gig(db, aztec["gig"]), aztec["other"])
    assert r["matching_slots"] == []
    assert r["blocked_by_offer"] is True


def test_a_genuine_misfit_is_not_blamed_on_an_offer(db, aztec):
    """The other direction, and the one a single boolean gets wrong if it
    is really `not matching_slots`: an act that matches nothing must not
    be labelled "offered out" when no offer exists."""
    db.execute(text("UPDATE gig_slots SET artist_type = 'DJ' "
                    "WHERE gig_id = :g"), {"g": aztec["gig"]})
    db.commit()
    r = _row(vl.roster_for_gig(db, aztec["gig"]), aztec["other"])
    assert r["matching_slots"] == []
    assert r["blocked_by_offer"] is False


# ── the chase feed: Offer Slot goes, Ask stays ──────────────────────────

def test_the_chase_row_loses_offer_slot(db, aztec):
    db.execute(text("UPDATE gig_slots SET status = 'booked' WHERE id = :s"),
               {"s": aztec["slot1"]})
    db.commit()
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    r = _row(vl.awaiting_reply(db, aztec["venue"], aztec["gig"]),
             aztec["chase"])
    assert r is not None, "the chase list lost the act entirely"
    # `canOffer` in gf-lineup-row.js is `matching_slots.length > 0`.
    assert r["matching_slots"] == [], "Offer Slot is still drawn"
    assert r["blocked_by_offer"] is True


def test_but_the_chase_row_keeps_ask(db, aztec):
    """THE OWNER'S OTHER HALF, and the one a single narrowing breaks:
    `askState` reads `matches_a_slot` and `can_nudge`, both derived from
    the UNNARROWED list. Narrow those too and the row reads "Does not fit
    this night" -- no Ask, no Offer Slot, and a false reason."""
    db.execute(text("UPDATE gig_slots SET status = 'booked' WHERE id = :s"),
               {"s": aztec["slot1"]})
    db.commit()
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    r = _row(vl.awaiting_reply(db, aztec["venue"], aztec["gig"]),
             aztec["chase"])
    assert r["matches_a_slot"] is True, (
        "the row now reads as a type mismatch, so Ask is gone too")
    assert r["can_nudge"] is True, "the Ask button is refused"


def test_a_real_misfit_still_loses_both(db, aztec):
    """The narrowing must not have made `matches_a_slot` unconditionally
    true -- which is what a careless fix to the test above looks like."""
    db.execute(text("UPDATE gig_slots SET artist_type = 'DJ' "
                    "WHERE gig_id = :g"), {"g": aztec["gig"]})
    db.commit()
    r = _row(vl.awaiting_reply(db, aztec["venue"], aztec["gig"]),
             aztec["chase"])
    assert r["matches_a_slot"] is False
    assert r["can_nudge"] is False


# ── the gate, which is what actually stops a double offer ───────────────

def test_pick_refuses_a_slot_already_offered(db, aztec):
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["other"],
                slot_id=aztec["slot2"])
    assert e.value.status == 409


def test_the_refusal_names_the_act_holding_it(db, aztec):
    """So the venue can find the offer to revoke. "That slot is not open"
    would send them looking at the slot table, where it IS open."""
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["other"],
                slot_id=aztec["slot2"])
    assert "Headline Act" in str(e.value.message), e.value.message


def test_the_other_slot_is_still_pickable(db, aztec):
    """The promise is per SLOT, not per night. A whole-gig block would
    stop a venue filling slot 1 while slot 2 is out, which is the normal
    way a two-band night gets built."""
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    out = vl.pick(db, aztec["venue"], aztec["gig"], aztec["other"],
                  slot_id=aztec["slot1"])
    db.commit()
    assert out["ok"] and int(out["slot_id"]) == aztec["slot1"]


def test_the_act_holding_the_offer_is_not_blocked_by_itself(db, aztec):
    """It has no availability row left to pick -- `finalize` consumed it --
    so this asserts the refusal it gets is that one and NOT the new
    promise check, which would be the gate fighting its own offer."""
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                slot_id=aztec["slot2"])
    assert "already offered to" not in str(e.value.message), e.value.message


def test_pick_with_no_slot_named_skips_the_promised_one(db, aztec):
    """`pick` resolves the slot itself when exactly one matches. It reads
    `_open_slots_matching`, which is deliberately NOT narrowed -- so this
    is the path that would quietly auto-pick the promised slot if the
    narrowing lived only in the feeds."""
    db.execute(text("UPDATE gig_slots SET status = 'booked' WHERE id = :s"),
               {"s": aztec["slot1"]})
    db.commit()
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["other"])
    assert e.value.status == 409


def test_finalize_refuses_a_pick_whose_slot_got_offered(db, aztec):
    """Re-asked at send time like every other rule there: the pick may be
    days old and the other door may have gone out meanwhile. Its own
    sentence, because "no longer matches that slot" would be a false
    explanation of a true refusal."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["other"],
            slot_id=aztec["slot2"])
    db.commit()
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    # Through `picks_for_venue`, which is the row shape `finalize` hands
    # it -- a hand-built SELECT here passed the promise check and then
    # KeyError'd on a column the earlier rules read, which is the test
    # staging a different function.
    picks = vl.picks_for_venue(db, aztec["venue"], gig_ids=[aztec["gig"]],
                               artist_ids=[aztec["other"]])
    assert len(picks) == 1, picks
    why = vl._why_not_sendable(db, dict(picks[0]), "2099-01-01",
                               venue_id=aztec["venue"])
    assert why and "already offered" in why, why


def test_finalize_itself_sends_nothing_in_that_case(db, aztec):
    """The reason the check is in `_why_not_sendable` and not only in the
    route: `finalize` is the one thing that mails an offer, and a skip
    there is what keeps the second one from going out."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["other"],
            slot_id=aztec["slot2"])
    db.commit()
    _send(db, aztec["gig"], aztec["head"], aztec["slot2"])
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]],
                      artist_ids=[aztec["other"]])
    assert not rep.get("sent"), rep
    assert rep.get("skipped"), rep
    assert "already offered" in (rep["skipped"][0].get("reason") or ""), rep


# ── and the third half of the same request: the Ask email ───────────────
#
# *"the Ask button is just letting the artist know about this date and for
# them to say if they are available or not. So, maybe we keep the Ask
# button visible, but alter the text in the artist email making it clear
# that the venue is simply getting availability, etc"*
#
# This is what makes keeping Ask honest on a night that is already
# promised. The email names the night's slots and does NOT narrow them --
# it describes the shape of the evening rather than offering any of it --
# so the sentence has to carry the whole disclaimer: not an offer, nothing
# held, others may be further along, and the offer email is the one you
# answer.

def _nudge_body():
    from backend.email_templates import TEMPLATES as EMAIL_TEMPLATES
    return EMAIL_TEMPLATES["venue_availability_nudge"]["body"]


def test_the_ask_email_says_it_is_not_an_offer():
    b = _nudge_body()
    assert "not an offer" in b, b[:200]
    assert "collecting availability" in b


def test_it_says_nothing_is_held():
    """The fear this corrects is the expensive one. An act that reads a
    question as a hold either turns down other work or ignores the next
    email from this venue."""
    b = _nudge_body()
    assert "Nothing is held for you" in b
    assert "committed to nothing" in b


def test_it_admits_the_venue_may_be_asking_others():
    """The sentence that makes an Ask honest on a night with an offer
    already out -- which is now a night the venue can still Ask about."""
    b = _nudge_body()
    assert "asking several acts" in b


def test_it_points_at_the_email_that_IS_answerable():
    """Otherwise the two emails read as the same thing, and an act that
    answered the question believes it answered the offer."""
    b = _nudge_body()
    assert "offer email" in b
    assert "accept or decline" in b


def test_it_still_does_not_ask_for_a_decline():
    """There is nothing to decline -- `nudge_for_availability` writes no
    row and sets no clock -- and inventing one would create a state the
    server cannot hold."""
    b = _nudge_body()
    assert "there is nothing to decline" in b


def test_the_new_sentences_introduce_no_variable():
    """A `{{name}}` the sender does not supply mails as literal braces,
    and `payout_scheduler`'s renderer does not escape at all. Pinned
    against the sender's actual variable list rather than eyeballed."""
    import re
    from backend.email_templates import TEMPLATES as EMAIL_TEMPLATES
    t = EMAIL_TEMPLATES["venue_availability_nudge"]
    used = set(re.findall(r"\{\{[#/]?(\w+)\}\}", t["subject"] + t["body"]))
    # What `venue_lineup._nudge_vars` builds, plus `email_lineup_vars`.
    known = {"artist_name", "venue_name", "date", "slots_table_rows",
             "artist_type", "band_formats", "repertoire", "artist_id",
             "gig_id", "pay", "styles",
             # The two answer buttons, added to the ask email on
             # 2026-12-04 and supplied by `_nudge_vars` (the `_html`
             # suffix is what makes it a composed-HTML key, so there is
             # nothing to add to `email_html_safe`'s named set). This
             # pin was not updated with it, so the suite reported a
             # literal-braces hazard for a variable the sender does in
             # fact build.
             "answer_buttons_html"}
    assert used <= known, used - known


def test_no_inverted_section_crept_in():
    """There is no `{{^var}}` pass in any of the four renderers, so an
    inverted section mails as literal text (CLAUDE.md)."""
    assert "{{^" not in _nudge_body()


# ── and the feed the "Mark Available Dates" button reads ────────────────
#
# 2026-12-02: *"if artist is a preferred artist of any venue that curates
# their own dates, this button should always be shown."* The old rule
# needed an upcoming gig in the calendar's loaded set, which made the
# button's presence depend on a fetch -- and on an init-order bug that
# left `window._abgAllGigs` undefined for the first paint. This column is
# what makes the button decidable from the preferred list alone, with no
# gig in hand.

class _Req:
    """The endpoint reads `artist_id` off the QUERY STRING, not a kwarg --
    its own comment says *"CRITICAL FIX: Get artist_id from query
    params"*. Passing it as a keyword silently resolves the account's
    LOWEST artist instead (the `_artist_for_user` trap), which for a
    single-artist fixture passes either way and would make this test
    useless the moment somebody added a second act."""

    def __init__(self, artist_id):
        self.query_params = {"artist_id": str(artist_id)}


def test_the_preferred_venues_feed_answers_venue_books(db):
    from backend.routes import preferred_artists as pa
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (500, 'A', 'B', 'pv@t.test', 'h'),
               (501, 'V', 'W', 'pv2@t.test', 'h'),
               (502, 'V', 'X', 'pv3@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name) VALUES (510, 500, 'Act')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, booking_mode) VALUES
            (520, 501, 'Hand Booked', 'venue_books'),
            (521, 502, 'Ordinary', 'artist_books')"""))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status) VALUES
            (520, 510, 'approved'), (521, 510, 'approved')"""))
    db.commit()

    class _U:
        id = 500
        is_admin = "false"

    rows = pa.artist_preferred_venues(request=_Req(510), user=_U(), db=db)
    by_id = {int(r["venue_id"]): r for r in rows}
    assert int(by_id[520]["venue_books"]) == 1, dict(by_id[520])
    assert int(by_id[521]["venue_books"]) == 0, dict(by_id[521])


def test_a_mixed_case_booking_mode_still_counts(db):
    """Through `booking_mode.venue_books_sql`, never a bare
    `= 'venue_books'` -- which would disagree with `normalize` on any
    stored value that is not already lower-case. The blasts read the same
    rule, so a drift here is a drift in who gets mailed."""
    from backend.routes import preferred_artists as pa
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (530, 'A', 'B', 'mc@t.test', 'h'),
               (531, 'V', 'W', 'mc2@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name) VALUES (540, 530, 'Act')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, booking_mode)
        VALUES (550, 531, 'Shouty', ' Venue_Books ')"""))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (550, 540, 'approved')"""))
    db.commit()

    class _U:
        id = 530
        is_admin = "false"

    rows = pa.artist_preferred_venues(request=_Req(540), user=_U(), db=db)
    assert int(rows[0]["venue_books"]) == 1, dict(rows[0])
