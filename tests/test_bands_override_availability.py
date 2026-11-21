"""The band overrides "I'm available this date".

2026-11-21, the owner: *"yes, we need to check availability with bands. Bands
override everything."*

At a `venue_books` venue an act cannot book; it says which nights it can play
and the venue picks. That answer is NOT a booking -- it sits in `gig_waitlist`
with `source='availability'` until Finalize, which can be weeks later -- and
nothing connected it to `member_days_off`. Three holes, all of them silent:

  1. the declaration never asked the band at all, while the BOOKING doors have
     warned since 2026-10-05 (`member_blackouts`);
  2. `finalize` re-checked the gig, the slot and the date but not the act, so
     it would email a booking offer to a band where nobody was free -- the one
     state `gig_reminders` already treats as not worth sending;
  3. a member could mark Friday off the day after the band said it could play
     Friday, and the venue kept planning around the stale answer.

The shape of the fix is the 2026-10-05 decision, unchanged: a four-piece whose
drummer is away is still a trio, so a PARTIAL absence only ever warns.
`everyone_off` is the one hard case, and it is the one resolver -- not a count
of the names `members_off()` returns, which also carries members derived as
busy with another band. The tests below pin both directions, because a gate
that refused everybody would pass a refusal-only suite just as well.
"""
import os
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm
from backend.services import member_availability as ma
from backend.services import venue_lineup as vl
from tests.conftest import create_real_table

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DAY = "2099-07-04"


def _user(uid):
    return types.SimpleNamespace(id=uid)


# ── fixture: a three-piece at a hand-booking venue, hand up for one night ──

@pytest.fixture
def band(db, seed_entities):
    """Artist 10 is a trio: owner user 1 plus members 4 and 5.

    Artist 11 (user 3) stays a one-person act, because the solo case is a
    different sentence and the same code path -- `everyone_off` is true the
    moment the only member is off.
    """
    # `_member_blackouts_for_gig` also derives members busy with another
    # band, which reaches this table. The suite had only ever source-checked
    # that helper, so nothing had run it against a database -- which is how
    # the two call sites below came to need their own try/except.
    create_real_table(db, "artist_external_gigs")
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (4, 'Scott', 'Drums', 'scott@t.test', 'h'),
               (5, 'Jim',   'Bass',  'jim@t.test',   'h')"""))
    db.execute(text("""
        INSERT INTO entity_users (user_id, entity_type, entity_id, role)
        VALUES (4, 'artist', 10, 'member'),
               (5, 'artist', 10, 'member')"""))
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books', "
                    "timezone = 'America/Chicago' WHERE id = 20"))
    # The acts have to MATCH the slot, or `_why_not_sendable` skips them for
    # that instead and the Finalize tests below would pass on the wrong
    # reason -- which is how a vacuous test looks from the outside.
    db.execute(text("""
        UPDATE artists SET artist_type = 'Live Band',
                           band_formats = 'Full Band', styles = 'Rock'
         WHERE id IN (10, 11)"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (970, 20, :d, '19:00', '22:00', 200, 'open', 1, 'Live Band', 0)
    """), {"d": DAY})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9701, 970, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
    db.commit()
    return {"gig": 970, "slot": 9701, "venue": 20,
            "trio": 10, "solo": 11,
            "owner": 1, "scott": 4, "jim": 5, "solo_user": 3}


def _mark_off(db, user_id, day=DAY, artist_id=0):
    db.execute(text("""
        INSERT INTO member_days_off (user_id, artist_id, day)
        VALUES (:u, :a, :d)"""),
        {"u": user_id, "a": artist_id, "d": day})
    db.commit()


def _declare(db, band, artist_id=None, picked=False, finalized=False):
    """A standing availability row, written the way `join_waitlist` writes it."""
    aid = artist_id or band["trio"]
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  picked_at, picked_slot_id, finalized_at)
        VALUES (:g, :a, :src, 0, :p, :ps, :f)"""),
        {"g": band["gig"], "a": aid, "src": bm.SOURCE_AVAILABILITY,
         "p": "2099-01-01 00:00:00" if picked else None,
         "ps": band["slot"] if picked else None,
         "f": "2099-01-02 00:00:00" if finalized else None})
    db.commit()


def _standing(db, gig, artist_id):
    return db.execute(text("""
        SELECT id FROM gig_waitlist
         WHERE gig_id = :g AND artist_id = :a AND source = :src"""),
        {"g": gig, "a": artist_id, "src": bm.SOURCE_AVAILABILITY}).first()


def _notes(db, user_id=None, ntype=None):
    sql = ("SELECT user_id, notification_type, title, message "
           "FROM notifications WHERE 1=1")
    p = {}
    if user_id is not None:
        sql += " AND user_id = :u"
        p["u"] = user_id
    if ntype is not None:
        sql += " AND notification_type = :t"
        p["t"] = ntype
    return db.execute(text(sql), p).mappings().all()


# ══════════════════════════════════════════════════════════════════════════
# 1. DECLARING — refused only when there is no line-up left
# ══════════════════════════════════════════════════════════════════════════

def test_a_band_with_everyone_off_cannot_say_it_is_available(db, band):
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    for u in (band["owner"], band["scott"], band["jim"]):
        _mark_off(db, u)
    assert ma.everyone_off(db, band["trio"], DAY) is True

    with pytest.raises(HTTPException) as e:
        join_waitlist(band["gig"], artist_id=band["trio"],
                      user=_user(band["owner"]), db=db)
    assert e.value.status_code == 409, e.value.status_code
    detail = str(e.value.detail).lower()
    assert "every member" in detail, detail
    # It must say what to do about it: a refusal the act cannot act on is a
    # dead end, and the day off is cleared on a different screen.
    assert "calendar" in detail, detail
    assert _standing(db, band["gig"], band["trio"]) is None, (
        "the refusal still wrote the row")


def test_a_solo_act_is_told_in_the_first_person(db, band):
    """Same code path, different sentence. "Every member of your line-up"
    reads as nonsense to a solo performer looking at their own calendar."""
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    _mark_off(db, band["solo_user"])
    with pytest.raises(HTTPException) as e:
        join_waitlist(band["gig"], artist_id=band["solo"],
                      user=_user(band["solo_user"]), db=db)
    detail = str(e.value.detail)
    assert detail.startswith("You have marked"), detail
    assert "every member" not in detail.lower(), detail


def test_one_member_away_does_not_refuse(db, band):
    """The 2026-10-05 rule, which this must not quietly reverse: a
    four-piece whose drummer is away is still a trio, and suppressing the
    answer takes the decision away from the band."""
    from backend.routes.waitlist import join_waitlist
    _mark_off(db, band["scott"])
    assert ma.everyone_off(db, band["trio"], DAY) is False
    out = join_waitlist(band["gig"], artist_id=band["trio"],
                        user=_user(band["owner"]), db=db)
    assert out["status"] == "joined", out
    assert _standing(db, band["gig"], band["trio"]) is not None


def test_a_band_with_nobody_marked_off_still_joins(db, band):
    """The control. A gate that refused everybody would satisfy every
    assertion above."""
    from backend.routes.waitlist import join_waitlist
    out = join_waitlist(band["gig"], artist_id=band["trio"],
                        user=_user(band["owner"]), db=db)
    assert out["status"] == "joined", out


def test_an_ordinary_venues_waitlist_is_not_gated(db, band):
    """Scope. The refusal lives in the `venue_books` branch on purpose: a
    cancellation waitlist is "tell me if this frees up", and a day off a
    month out is no reason to refuse that.
    """
    from backend.routes.waitlist import join_waitlist
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time,
                          pay, status, is_multi_slot)
        VALUES (971, 21, 11, :d, '19:00', '22:00', 200, 'booked', 0)"""),
        {"d": DAY})
    db.commit()
    for u in (band["owner"], band["scott"], band["jim"]):
        _mark_off(db, u)
    out = join_waitlist(971, artist_id=band["trio"],
                        user=_user(band["owner"]), db=db)
    assert out["status"] == "joined", out


# ══════════════════════════════════════════════════════════════════════════
# 2. THE WARNING ON THE WAY IN — one endpoint, both availability screens
# ══════════════════════════════════════════════════════════════════════════

def test_date_conflicts_names_who_is_away_and_whether_anybody_is_left(db, band):
    from backend.routes.waitlist import get_artist_date_conflicts
    _mark_off(db, band["scott"])
    out = get_artist_date_conflicts(band["trio"], date=DAY,
                                    user=_user(band["owner"]), db=db)
    names = [m["name"] for m in out["members_off"]]
    assert any("Scott" in n for n in names), out["members_off"]
    assert out["everyone_off"] is False, out


def test_date_conflicts_says_nothing_when_the_whole_band_is_free(db, band):
    """A payload that always warned would make the dialog noise, and the
    bulk list opens this dialog once per date."""
    from backend.routes.waitlist import get_artist_date_conflicts
    out = get_artist_date_conflicts(band["trio"], date=DAY,
                                    user=_user(band["owner"]), db=db)
    assert out["members_off"] == [], out
    assert out["everyone_off"] is False, out


def test_date_conflicts_marks_the_askers_own_row(db, band):
    """`is_self` is what lets the dialog say "You" instead of printing the
    reader's own name back at them in the third person."""
    from backend.routes.waitlist import get_artist_date_conflicts
    _mark_off(db, band["owner"])
    out = get_artist_date_conflicts(band["trio"], date=DAY,
                                    user=_user(band["owner"]), db=db)
    assert len(out["members_off"]) == 1, out["members_off"]
    assert out["members_off"][0]["is_self"] is True, out["members_off"]

    # And NOT for somebody else's row, which is the half that would make the
    # flag useless.
    other = get_artist_date_conflicts(band["trio"], date=DAY,
                                      user=_user(band["scott"]), db=db)
    assert other["members_off"][0]["is_self"] is False, other["members_off"]


def test_everyone_off_travels_with_the_warning(db, band):
    """The dialog needs the hard case in the same payload: it offers no
    "available anyway" button for it, because the server refuses."""
    from backend.routes.waitlist import get_artist_date_conflicts
    for u in (band["owner"], band["scott"], band["jim"]):
        _mark_off(db, u)
    out = get_artist_date_conflicts(band["trio"], date=DAY,
                                    user=_user(band["owner"]), db=db)
    assert out["everyone_off"] is True, out
    assert len(out["members_off"]) == 3, out["members_off"]


def test_members_off_forwards_the_asker(db, band):
    """The service is the single door to `_member_blackouts_for_gig`; the
    `current_user_id` kwarg exists so a caller does not have to reach past
    it into the route module to get `is_self`."""
    _mark_off(db, band["owner"])
    plain = ma.members_off(db, band["trio"], DAY)
    assert plain and plain[0]["is_self"] is False, plain
    mine = ma.members_off(db, band["trio"], DAY,
                          current_user_id=band["owner"])
    assert mine and mine[0]["is_self"] is True, mine


# ══════════════════════════════════════════════════════════════════════════
# 3. FINALIZE — the last gate before an offer email
# ══════════════════════════════════════════════════════════════════════════

def test_finalize_skips_an_act_whose_whole_line_up_went_away(db, band,
                                                             monkeypatch):
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda *a, **k: sent.append(k or a))

    _declare(db, band, picked=True)
    for u in (band["owner"], band["scott"], band["jim"]):
        _mark_off(db, u)

    rep = vl.finalize(db, band["venue"], gig_ids=[band["gig"]])
    assert rep["sent_count"] == 0, rep
    assert rep["skipped_count"] == 1, rep
    assert sent == [], f"an offer went out anyway: {sent}"
    reason = " ".join(str(s) for s in rep.get("skipped", []))
    assert "free" in reason.lower(), rep


def test_the_skip_reason_names_nobody(db, band):
    """The owner chose to show the venue nothing about member availability.
    A skip reason has to exist -- a Finalize that silently sends nine of
    twelve is this feature's worst failure -- but it says the night will
    not work, never who is away."""
    _declare(db, band, picked=True)
    for u in (band["owner"], band["scott"], band["jim"]):
        _mark_off(db, u)
    rep = vl.finalize(db, band["venue"], gig_ids=[band["gig"]])
    blob = str(rep)
    # The ACT's name is in the report by design -- the venue picked them.
    # What must not be there is a MEMBER's.
    for name in ("Scott", "Jim", "Drums", "Bass"):
        assert name not in blob, (
            f"Finalize told the venue {name} is away: {blob}")
    reason = rep["skipped"][0]["reason"]
    assert reason == "nobody in that act's line-up is free that night", reason


def test_finalize_still_sends_when_one_member_is_away(db, band, monkeypatch):
    """The other direction. The gate must not turn every absence into a
    skipped night -- that would quietly stop the feature working."""
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda *a, **k: sent.append(k or a) or True)

    _declare(db, band, picked=True)
    _mark_off(db, band["scott"])
    rep = vl.finalize(db, band["venue"], gig_ids=[band["gig"]])
    assert rep["skipped_count"] == 0, rep
    assert rep["sent_count"] == 1, rep


def test_the_finalize_gate_falls_open_on_a_lookup_failure(db, band,
                                                          monkeypatch):
    """Not knowing is no reason to withhold an offer the venue decided to
    send -- the same direction as the suspension gate."""
    _declare(db, band, picked=True)
    monkeypatch.setattr(ma, "everyone_off",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    rep = vl.finalize(db, band["venue"], gig_ids=[band["gig"]])
    assert rep["skipped_count"] == 0, rep


# ══════════════════════════════════════════════════════════════════════════
# 4. A STANDING ANSWER GOING STALE
# ══════════════════════════════════════════════════════════════════════════

def test_one_member_marking_off_warns_the_band_and_keeps_the_row(db, band):
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band)
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)

    assert _standing(db, band["gig"], band["trio"]) is not None, (
        "a single member's day off withdrew the band's answer")
    told = {n["user_id"] for n in _notes(db, ntype="availability_member_off")}
    assert told == {band["owner"], band["jim"]}, told


def test_the_member_who_clicked_is_not_told_what_they_just_did(db, band):
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band)
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)
    assert _notes(db, user_id=band["scott"]) == [], (
        "the clicker was notified of their own click")


def test_the_last_member_off_withdraws_the_row_and_tells_everyone(db, band):
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band)
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)

    assert _standing(db, band["gig"], band["trio"]) is None, (
        "nobody can play and the venue is still being offered the act")
    told = {n["user_id"]
            for n in _notes(db, ntype="availability_withdrawn_no_lineup")}
    # The clicker INCLUDED this time: a row was deleted on their behalf and
    # re-marking it is the only way back.
    assert told == {band["owner"], band["jim"], band["scott"]}, told
    msg = _notes(db, ntype="availability_withdrawn_no_lineup")[0]["message"]
    assert "Bobs Bar" in msg, msg
    assert DAY in msg, msg


def test_the_venue_hears_only_when_it_had_already_picked_them(db, band):
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band, picked=True)
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)
    venue_told = _notes(db, user_id=2, ntype="availability_withdrawn")
    assert len(venue_told) == 1, venue_told


def test_an_unpicked_withdrawal_is_nobodys_news_at_the_venue(db, band):
    """Same rule as a manual withdrawal: the venue has not acted on the
    answer, and a message per change of mind makes the list noise."""
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band, picked=False)
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)
    assert _notes(db, user_id=2) == [], _notes(db, user_id=2)


def test_a_finalized_row_is_never_touched(db, band):
    """By then it is a booking with a contract, possibly a charge, and its
    own cancellation rules. Deleting half of one from a calendar click is
    the worst thing this could do."""
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band, finalized=True)
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)
    assert _standing(db, band["gig"], band["trio"]) is not None, (
        "a finalized row -- a booking -- was deleted by a day-off click")
    # And nothing was SAID either. `_withdraw_stale`'s DELETE carries its own
    # `finalized_at IS NULL`, so dropping the filter from the query that
    # feeds it leaves the row intact and still mails the band "we withdrew
    # your availability" about a booking that is very much still on. The row
    # assertion alone passes on the second guard and misses that entirely.
    assert _notes(db) == [], (
        "a finalized row produced a notification: %s" % _notes(db))


def test_clearing_a_day_withdraws_nothing(db, band):
    """The toggle is a toggle. Clearing frees people up; running the
    recheck there would be the only way to withdraw a row for a date the
    band had just made itself MORE available for."""
    from backend.routes.availability import toggle_my_day_off
    _declare(db, band)
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    _mark_off(db, band["scott"])
    # Clearing one of the three.
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)
    assert _standing(db, band["gig"], band["trio"]) is not None
    assert _notes(db) == [], _notes(db)


def test_a_band_scoped_day_off_leaves_another_bands_answer_alone(db, band):
    """Scope is the whole subtlety of `member_days_off`: an `artist_id = N`
    row is "I'm booked with the other band", and it must not pull the
    availability the OTHER band gave."""
    _declare(db, band, artist_id=band["trio"])
    _declare(db, band, artist_id=band["solo"])
    # Charlie (user 3) owns the solo act and is also added to the trio, then
    # marks off for the trio only.
    db.execute(text("""
        INSERT INTO entity_users (user_id, entity_type, entity_id, role)
        VALUES (3, 'artist', 10, 'member')"""))
    db.commit()
    ma.recheck_standing_availability(db, 3, [DAY])  # nothing marked yet
    _mark_off(db, 3, artist_id=band["trio"])
    out = ma.recheck_standing_availability(db, 3, [DAY])
    assert [p[0] for p in out["warned"]] == [band["trio"]], out
    assert out["withdrawn"] == [], out
    assert _standing(db, band["gig"], band["solo"]) is not None


def test_the_recheck_does_nothing_without_a_standing_answer(db, band):
    """The common case by far. A member marking a day off must not become a
    notification every time."""
    from backend.routes.availability import toggle_my_day_off
    toggle_my_day_off({"day": DAY}, user=_user(band["scott"]), db=db)
    assert _notes(db) == [], _notes(db)


def test_a_cancelled_gigs_row_is_left_alone(db, band):
    _declare(db, band)
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": band["gig"]})
    db.commit()
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    out = ma.recheck_standing_availability(db, band["scott"], [DAY])
    assert out == {"withdrawn": [], "warned": []}, out


# ══════════════════════════════════════════════════════════════════════════
# 5. EVERY DOOR THAT WRITES member_days_off
# ══════════════════════════════════════════════════════════════════════════

def _code_only_py(path):
    """Source with comments and docstrings removed, so a check cannot match
    its own prose. Nine checks in this repo have."""
    import tokenize
    out, prev = [], None
    with open(path, "rb") as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type in (tokenize.COMMENT, tokenize.NL):
                continue
            if tok.type == tokenize.STRING and prev in (None, tokenize.INDENT,
                                                        tokenize.NEWLINE,
                                                        tokenize.DEDENT):
                prev = tok.type
                continue
            out.append(tok.string)
            prev = tok.type
    return " ".join(out)


# Every function in routes/availability.py that INSERTs into member_days_off.
# A fourth one is the live failure mode: it would write days off that no
# standing answer is ever re-checked against, and nothing would look wrong.
WRITE_DOORS = ["_toggle_day", "set_weekday_occurrences", "set_day_scope"]


def test_every_door_that_writes_member_days_off_rechecks():
    src = _code_only_py(os.path.join(ROOT, "backend", "routes",
                                     "availability.py"))
    # The door list itself has to stay honest.
    found = [ln for ln in src.split(" def ") if "member_days_off" in ln]
    assert "_recheck_availability" in src, (
        "routes/availability.py no longer calls the recheck at all")
    assert src.count("_recheck_availability (") >= len(WRITE_DOORS) + 1, (
        "fewer call sites than doors — one of %s writes days off without "
        "re-checking the band's standing answers" % WRITE_DOORS)
    assert found, "no function in that module writes member_days_off any more"


def test_the_weekday_door_rechecks_every_day_it_marked(db, band):
    """"Repeat weekly" can mark a year of Saturdays in one call, and a
    standing answer on any of them is exactly as stale as one a single
    click would have hit."""
    from backend.routes.availability import set_weekday_occurrences
    _declare(db, band)
    _mark_off(db, band["owner"])
    _mark_off(db, band["jim"])
    # The window is relative to today, so the gig has to be inside it.
    import datetime as _dt
    near = (_dt.date.today() + _dt.timedelta(days=14)).isoformat()
    db.execute(text("UPDATE gigs SET date = :d WHERE id = :g"),
               {"d": near, "g": band["gig"]})
    db.execute(text("DELETE FROM member_days_off"))
    db.commit()
    for u in (band["owner"], band["jim"]):
        _mark_off(db, u, day=near)

    set_weekday_occurrences({"day": near, "dates": [near], "months": 1},
                            user=_user(band["scott"]), db=db)
    assert _standing(db, band["gig"], band["trio"]) is None, (
        "the weekday door marked the last member off and left the band on "
        "the venue's list")


def test_the_scope_door_rechecks(db, band):
    """Widening a day from one band to "all" brings bands under it that
    were not covered a moment ago."""
    from backend.routes.availability import set_day_scope
    import datetime as _dt
    near = (_dt.date.today() + _dt.timedelta(days=21)).isoformat()
    db.execute(text("UPDATE gigs SET date = :d WHERE id = :g"),
               {"d": near, "g": band["gig"]})
    db.commit()
    _declare(db, band)
    _mark_off(db, band["owner"], day=near)
    _mark_off(db, band["jim"], day=near)
    _mark_off(db, band["scott"], day=near, artist_id=11)   # another band only
    assert _standing(db, band["gig"], band["trio"]) is not None

    set_day_scope({"day": near, "bands": "all"},
                  user=_user(band["scott"]), db=db)
    assert _standing(db, band["gig"], band["trio"]) is None, (
        "re-scoping a day to every band left a standing answer nobody in "
        "the line-up can honor")


# ══════════════════════════════════════════════════════════════════════════
# 6. ONE RESOLVER
# ══════════════════════════════════════════════════════════════════════════

def test_the_gate_is_everyone_off_not_a_count_of_names(db):
    """`members_off()` is the richer list: it also names members DERIVED as
    busy with another band, which `SQL_NO_MEMBER_FREE` does not consider.
    Gating on `len(members_off()) == roster` would be a second resolver, and
    the two would drift the first time either changed -- the `gig_spec`
    lesson. It would also drift in the DESTRUCTIVE direction here, deleting
    answers `everyone_off` would have kept.
    """
    src = _code_only_py(os.path.join(ROOT, "backend", "routes",
                                     "waitlist.py"))
    assert "_all_members_off" in src, (
        "join_waitlist no longer consults everyone_off")
    svc = _code_only_py(os.path.join(ROOT, "backend", "services",
                                     "member_availability.py"))
    assert "everyone_off ( db , artist_id , day )" in svc, (
        "recheck_standing_availability no longer gates on everyone_off")


def test_a_band_with_no_members_is_never_treated_as_unavailable(db, band):
    """The EXISTS guard in `SQL_NO_MEMBER_FREE`. A band row with no user and
    no entity_users would otherwise satisfy "every member is off"
    vacuously, and be refused forever."""
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state)
        VALUES (99, NULL, 'Orphan Act', 'Nashville', 'TN')"""))
    db.commit()
    assert ma.everyone_off(db, 99, DAY) is False


# ══════════════════════════════════════════════════════════════════════════
# 7. THE CLIENT SIDE, AND THE DEPLOY
# ══════════════════════════════════════════════════════════════════════════

def test_the_mark_available_dialog_under_node():
    """Drives tests/js/band_availability_dialog.js, which slices the real
    `_gmMarkAvailable` out of gig-modal.js.

    `_gmMarkAvailable` is the one door for both availability surfaces -- the
    modal button and the bulk list, which calls it per row -- and in the
    `everyone_off` case it must not reach the POST at all, because the
    server answers that with a 409.
    """
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "band_availability_dialog.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_modal_script_moved_its_cache_buster():
    """A JS fix is not live until every page's `?v=` moves."""
    import re
    expect = {"gig-modal.js": 68, "calendar-subscribe.js": 6,
              "venue.create-gigs.js": 308, "venue-lineup.js": 7,
              "artist-availability-bulk.js": 2}
    app = os.path.join(ROOT, "app")
    seen = {k: set() for k in expect}
    for name in os.listdir(app):
        if not name.endswith(".html"):
            continue
        with open(os.path.join(app, name), encoding="utf-8") as fh:
            page = fh.read()
        for js in expect:
            for m in re.finditer(re.escape(js) + r"\?v=(\d+)", page):
                seen[js].add(int(m.group(1)))
    for js, floor in expect.items():
        assert seen[js], "%s is not loaded by any page" % js
        assert min(seen[js]) >= floor, (
            "%s is served at v=%s on some page, below the v=%s this change "
            "needs" % (js, sorted(seen[js]), floor))
        assert len(seen[js]) == 1, (
            "%s is served at %s -- one page kept an older copy"
            % (js, sorted(seen[js])))
