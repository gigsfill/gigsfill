"""The two booking models, driven end to end and compared.

2026-11-23, the owner: *"venue choses option in settings, this completely
changes [the] gigsfill model they use, either artist books automatically
or venue user tracks all artist availability and they decide who plays
when. after calendar is done, the notify all artists of their times. if
contract enabled, artist fills out contract, venue countersigns, gig is
booked and shows on calendar as such. gigs cancel from artist or venue is
handled same. then, verify that our original model is still in place."*

Two venues are built identical in every respect but `venues.booking_mode`,
the same act is booked at each through that mode's own path, and the
resulting rows are compared. That comparison is the point: "handled the
same" is not a property either model has on its own, and no amount of
reading either path tells you they agree.

**The contract leg had no coverage at all before this file.** Nothing in
the suite had ever set `venue_contracts.require_for_booking`, in either
model -- so "artist signs, venue countersigns, gig is booked" was entirely
untested, which is how the two defects below survived. Both are
pre-existing and neither is specific to hand-booking:

  * `_run_prebooking_checks` refused a hold-invited act who was not
    approved-preferred -- 403 "Artist is not approved for this venue",
    raised AFTER the act had signed. The same offer booked fine when the
    venue had no contract requirement, because `respond_to_hold_offer`
    has no such gate. So one offer succeeded or failed depending on a
    setting that is meant to add a signature, not change who may play.
    A validated hold invitation now authorizes, beside the blast token
    that already did.
  * `book_with_contract`'s hold-status guard tested its token for
    non-emptiness while its comment said "valid". `hold_token: "x"` stood
    it down, so an approved-preferred artist could book a slot on a gig
    held for somebody else. It calls `booking_mode.hold_invited` now.
"""
import asyncio
import json
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm
from backend.services import venue_lineup as vl
from tests.conftest import create_real_table


def _req(body=None, **q):
    """A stand-in for the FastAPI Request these endpoints read.

    `.body()` is awaited by the cancel endpoints, `.client.host` is
    recorded as the signature IP, and `.query_params` carries artist_id
    on the ones that take it there.
    """
    r = types.SimpleNamespace(
        client=types.SimpleNamespace(host="127.0.0.1"),
        headers={"accept": "application/json"}, query_params=q)
    payload = json.dumps(body or {}).encode()

    async def _b():
        return payload
    r.body = _b
    return r


@pytest.fixture
def two_venues(db):
    """One venue in each mode, identical otherwise.

    Different DATES on purpose: the same act cannot hold two gigs in the
    same hours, and `_enforce_no_artist_time_overlap` is right to refuse
    it -- so a shared date would make the second leg fail for a reason
    that has nothing to do with the mode.

    Bangor, ME, away from every other fixture venue in this suite: a
    module-scoped neighbour has twice leaked into a radius query here and
    made a test pass vacuously.
    """
    create_real_table(db, "entity_payment_settings", "venue_tax_settings",
                      "preferred_artists", "venue_contracts", "gig_contracts",
                      "transactions", "notifications")
    db.execute(text("""INSERT INTO users (id,first_name,last_name,email,password_hash)
        VALUES (500,'Hand','Owner','hand@t.test','h'),
               (501,'Open','Owner','open@t.test','h'),
               (502,'The','Act','act@t.test','h')"""))
    db.execute(text("""INSERT INTO venues
        (id,user_id,venue_name,city,state,booking_mode,timezone)
        VALUES (500,500,'Hand Room','Bangor','ME','venue_books','America/New_York'),
               (501,501,'Open Room','Bangor','ME','artist_books','America/New_York')"""))
    db.execute(text("""INSERT INTO artists
        (id,user_id,name,city,state,artist_type,band_formats,styles)
        VALUES (510,502,'The Act','Bangor','ME','Live Band','Full Band','Rock')"""))
    for vid, gid, sid, day in ((500, 600, 650, '2099-07-04'),
                               (501, 601, 651, '2099-07-11')):
        db.execute(text("""INSERT INTO gigs (id,venue_id,date,start_time,end_time,
                             pay,status,artist_type,is_multi_slot,is_draft,title)
            VALUES (:g,:v,:d,'20:00','23:00',400,'open','Live Band',1,0,'Night')"""),
                   {"g": gid, "v": vid, "d": day})
        db.execute(text("""INSERT INTO gig_slots (id,gig_id,slot_number,start_time,
                             end_time,pay,status,artist_type,band_formats,styles)
            VALUES (:s,:g,1,'20:00','23:00',400,'open','Live Band','Full Band','Rock')"""),
                   {"s": sid, "g": gid})
        db.execute(text("""INSERT INTO preferred_artists (venue_id,artist_id,status)
            VALUES (:v,510,'approved')"""), {"v": vid})
    db.execute(text("""INSERT OR REPLACE INTO entity_payment_settings
        (entity_type,entity_id,stripe_connect_account_id,
         stripe_connect_onboarding_complete)
        VALUES ('artist',510,'acct_test',1)"""))
    db.commit()
    return {"hand_venue": 500, "open_venue": 501,
            "hand_gig": 600, "open_gig": 601,
            "hand_slot": 650, "open_slot": 651, "act": 510,
            "hand_user": 500, "open_user": 501, "act_user": 502}


def _require_contracts(db, *venue_ids):
    for vid in venue_ids:
        db.execute(text("""INSERT INTO venue_contracts (venue_id,contract_type,
                             name,is_active,require_for_booking,contract_body)
            VALUES (:v,'auto_generated','Standard',1,1,'Body for {{gig_date}}')"""),
                   {"v": vid})
    db.commit()


def _leg(w, mode):
    """(venue_id, gig_id, slot_id, venue_user_id) for one mode."""
    if mode == "hand":
        return (w["hand_venue"], w["hand_gig"], w["hand_slot"], w["hand_user"])
    return (w["open_venue"], w["open_gig"], w["open_slot"], w["open_user"])


def _snapshot(db, gig_id, slot_id):
    """Everything a booking is supposed to leave behind.

    Compared between the two models rather than asserted per model: the
    owner's requirement is that they AGREE, and a per-model assertion
    passes happily while they diverge.
    """
    g = db.execute(text("""SELECT status, artist_id, hold_status
                             FROM gigs WHERE id=:g"""),
                   {"g": gig_id}).mappings().first()
    s = db.execute(text("SELECT status, artist_id FROM gig_slots WHERE id=:s"),
                   {"s": slot_id}).mappings().first()
    return {
        "gig": dict(g) if g else None,
        "slot": dict(s) if s else None,
        "contract": db.execute(
            text("SELECT status FROM gig_contracts WHERE gig_id=:g"),
            {"g": gig_id}).scalar(),
        "txns": [tuple(r) for r in db.execute(text(
            """SELECT transaction_type, status FROM transactions
                WHERE gig_id=:g ORDER BY transaction_type"""),
            {"g": gig_id}).fetchall()],
        "notifs": sorted(r[0] for r in db.execute(text(
            "SELECT notification_type FROM notifications WHERE gig_id=:g"),
            {"g": gig_id}).fetchall()),
    }


def _book(db, w, mode, monkeypatch, signature="The Act"):
    """Book the act at one venue, through that mode's own door.

    This is where the two models differ and the only place they are
    allowed to: the hand-booking venue goes availability -> pick ->
    finalize -> the offer's token, the ordinary one books directly.
    Everything after -- the contract, the countersign, the money, the
    calendar -- is the same machinery, which is the claim under test.
    """
    from backend.routes.contracts import book_with_contract
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email", lambda *a, **k: None)
    vid, gid, sid, _vuser = _leg(w, mode)
    payload = {"artist_id": w["act"], "slot_id": sid,
               "signature_name": signature, "filled_fields": {}}
    if mode == "hand":
        db.execute(text("""INSERT INTO gig_waitlist (gig_id,artist_id,source,position)
                           VALUES (:g,:a,'availability',0)"""),
                   {"g": gid, "a": w["act"]})
        db.commit()
        vl.pick(db, vid, gid, w["act"], slot_id=sid)
        db.commit()
        rep = vl.finalize(db, vid, gig_ids=[gid])
        assert rep["sent_count"] == 1, rep
        payload["hold_token"] = db.execute(
            text("SELECT offer_token FROM gig_waitlist WHERE gig_id=:g"),
            {"g": gid}).scalar()
    return book_with_contract(gid, payload, _req(),
                              user=types.SimpleNamespace(id=w["act_user"]), db=db)


def _countersign(db, w, mode):
    vid, gid, _sid, vuser = _leg(w, mode)
    from backend.routes.contracts import countersign_contract
    cid = db.execute(text("SELECT id FROM gig_contracts WHERE gig_id=:g"),
                     {"g": gid}).scalar()
    out = countersign_contract(cid, {"signature_name": "Owner"}, _req(),
                               user=types.SimpleNamespace(id=vuser), db=db)
    db.commit()
    return out


# ── the setting that switches models ────────────────────────────────────

@pytest.mark.parametrize("stored,expected", [
    ("venue_books", bm.VENUE_BOOKS),
    ("Venue_Books", bm.VENUE_BOOKS),
    ("  VENUE_BOOKS  ", bm.VENUE_BOOKS),
    ("artist_books", bm.ARTIST_BOOKS),
    ("nonsense", bm.ARTIST_BOOKS),
    (None, bm.ARTIST_BOOKS),
    ("", bm.ARTIST_BOOKS),
])
def test_whatever_is_stored_reads_as_one_of_the_two_models(db, two_venues,
                                                           stored, expected):
    """An unrecognized value must read as the ORIGINAL model. Switching a
    venue into hand-booking by accident takes its artists' ability to book
    away, which looks to everyone involved like the platform broke."""
    db.execute(text("UPDATE venues SET booking_mode=:m WHERE id=500"),
               {"m": stored})
    db.commit()
    assert bm.mode_of(db, two_venues["hand_venue"]) == expected


def test_the_setting_is_normalized_on_the_way_in(db, two_venues):
    """`PUT /api/venues/{id}` is what the Preferences toggle calls."""
    import inspect
    from backend.routes.venues import update_venue
    src = inspect.getsource(update_venue)
    assert "_bm_normalize(data.get(\"booking_mode\"))" in src, (
        "the venue update endpoint must put booking_mode through "
        "booking_mode.normalize, or a typo becomes a third mode")


# ── the original model, still in place ──────────────────────────────────

def test_an_artist_still_books_directly_at_an_ordinary_venue(db, two_venues,
                                                              monkeypatch):
    """The oldest path on the platform, with no contract in the way."""
    from backend.routes.gigs import book_slot
    w = two_venues
    out = book_slot(w["open_gig"], w["open_slot"],
                    _req(artist_id=str(w["act"])),
                    user=types.SimpleNamespace(id=w["act_user"]), db=db)
    assert out["ok"] is True, out
    snap = _snapshot(db, w["open_gig"], w["open_slot"])
    assert snap["slot"] == {"status": "booked", "artist_id": w["act"]}, snap
    assert snap["txns"] == [("artist_payout", "scheduled"),
                            ("venue_charge", "scheduled")], snap
    assert snap["notifs"] == ["gig_booked", "gig_booked"], snap


def test_the_same_click_is_refused_at_a_hand_booking_venue(db, two_venues):
    """And refused with a route forward, not just a no."""
    from fastapi import HTTPException
    from backend.routes.gigs import book_slot
    w = two_venues
    with pytest.raises(HTTPException) as e:
        book_slot(w["hand_gig"], w["hand_slot"], _req(artist_id=str(w["act"])),
                  user=types.SimpleNamespace(id=w["act_user"]), db=db)
    assert e.value.status_code == 409
    assert "available" in str(e.value.detail).lower(), e.value.detail
    snap = _snapshot(db, w["hand_gig"], w["hand_slot"])
    assert snap["slot"] == {"status": "open", "artist_id": None}, snap
    assert snap["txns"] == [] and snap["notifs"] == [], snap


def test_all_three_booking_doors_carry_the_gate():
    """CLAUDE.md names three, and records the third as the one a gate
    added by following a call has historically missed."""
    import inspect
    from backend.routes.contracts import book_with_contract
    from backend.routes.gigs import book_gig, book_slot
    for fn in (book_gig, book_slot, book_with_contract):
        assert "block_direct_booking" in inspect.getsource(fn), fn.__name__


# ── the hand-booking chain, all the way to a booked slot ────────────────

def test_the_hand_booking_chain_ends_in_a_booked_slot(db, two_venues,
                                                       monkeypatch):
    """availability -> pick -> finalize -> sign -> countersign -> booked.

    The owner's description of the feature, as one test. Note where the
    booking actually lands: the artist's signature leaves the slot in
    `awaiting_venue_contract`, and only the countersign books it and
    creates the money -- deliberate, so a venue that never countersigns
    is never charged.
    """
    w = two_venues
    _require_contracts(db, w["hand_venue"])
    out = _book(db, w, "hand", monkeypatch)
    assert out["ok"] is True and out["contract_status"] == "artist_signed", out
    mid = _snapshot(db, w["hand_gig"], w["hand_slot"])
    assert mid["slot"] == {"status": "awaiting_venue_contract",
                           "artist_id": w["act"]}, mid
    assert mid["txns"] == [], (
        "the venue must not be charged before it countersigns: %s" % mid)

    _countersign(db, w, "hand")
    end = _snapshot(db, w["hand_gig"], w["hand_slot"])
    assert end["slot"] == {"status": "booked", "artist_id": w["act"]}, end
    assert end["gig"]["status"] == "booked", end
    assert end["contract"] == "fully_signed", end
    assert end["txns"] == [("artist_payout", "scheduled"),
                           ("venue_charge", "scheduled")], end


def test_finalize_is_what_tells_the_acts_their_times(db, two_venues,
                                                      monkeypatch):
    """*"after calendar is done, the notify all artists of their times"*.

    Asserted at the sender, with the slot it was told to describe: an
    offer naming the wrong set is the defect this feature has had before.
    """
    w = two_venues
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda *a, **k: sent.append((a, k)))
    db.execute(text("""INSERT INTO gig_waitlist (gig_id,artist_id,source,position)
                       VALUES (:g,:a,'availability',0)"""),
               {"g": w["hand_gig"], "a": w["act"]})
    db.commit()
    vl.pick(db, w["hand_venue"], w["hand_gig"], w["act"], slot_id=w["hand_slot"])
    db.commit()
    assert sent == [], "picking sent something"      # still silent
    rep = vl.finalize(db, w["hand_venue"], gig_ids=[w["hand_gig"]])
    assert rep["sent_count"] == 1, rep
    assert len(sent) == 1, sent
    assert rep["sent"][0]["slot_id"] == w["hand_slot"], rep["sent"]


# ── the two models agree, which is the whole requirement ────────────────

def test_the_two_models_end_in_the_same_booked_state(db, two_venues,
                                                      monkeypatch):
    """*"gig is booked and shows on calendar as such"* -- the same way in
    both models. Compared, not asserted twice: a per-model assertion is
    happy while the two drift."""
    w = two_venues
    _require_contracts(db, w["hand_venue"], w["open_venue"])
    out = {}
    for mode in ("hand", "open"):
        _book(db, w, mode, monkeypatch)
        _countersign(db, w, mode)
        _vid, gid, sid, _u = _leg(w, mode)
        out[mode] = _snapshot(db, gid, sid)
    assert out["hand"] == out["open"], (
        "the two models left different state behind:\n hand=%s\n open=%s"
        % (out["hand"], out["open"]))
    assert out["hand"]["slot"]["status"] == "booked", out["hand"]
    assert out["hand"]["contract"] == "fully_signed", out["hand"]


@pytest.mark.parametrize("canceller,uid_key", [
    ("artist", "act_user"),
    ("venue", None),
])
def test_a_cancellation_is_handled_the_same_in_both_models(db, two_venues,
                                                            monkeypatch,
                                                            canceller, uid_key):
    """*"gigs cancel from artist or venue is handled same"*.

    Both directions, both models, one comparison each. The gig returns to
    `open` with its slot free, the contract and the money are gone, and
    both sides are notified -- identically whichever model the venue is on.
    """
    w = two_venues
    _require_contracts(db, w["hand_venue"], w["open_venue"])
    from backend.routes.gigs import cancel_gig
    loop = asyncio.new_event_loop()
    try:
        out = {}
        for mode in ("hand", "open"):
            _book(db, w, mode, monkeypatch)
            _countersign(db, w, mode)
            _vid, gid, sid, vuser = _leg(w, mode)
            uid = w[uid_key] if uid_key else vuser
            res = loop.run_until_complete(cancel_gig(
                gid, _req({"cancelled_by": canceller,
                           "cancellation_reason": "van broke"}),
                db=db, user=types.SimpleNamespace(id=uid)))
            assert res["ok"] is True, res
            out[mode] = _snapshot(db, gid, sid)
    finally:
        loop.close()
    # The requirement: whatever happens, it happens the same way in both
    # models. Compared before anything is asserted about the shape.
    assert out["hand"] == out["open"], (
        "a %s cancellation left different state behind:\n hand=%s\n open=%s"
        % (canceller, out["hand"], out["open"]))
    assert out["hand"]["contract"] is None, out
    assert out["hand"]["txns"] == [], (
        "a cancelled booking must leave no money behind: %s" % out["hand"])
    if canceller == "artist":
        # The act drops out; the venue keeps its date and can refill it.
        assert out["hand"]["slot"] == {"status": "open",
                                       "artist_id": None}, out
        assert out["hand"]["gig"]["status"] == "open", out
        assert out["hand"]["notifs"] == ["gig_cancelled",
                                         "gig_cancelled"], out
    else:
        # The venue cancels its own night, so the night goes. Asserted
        # rather than glossed: it is the one place the two cancellations
        # legitimately differ from each other, and a test that accepted
        # either shape would also accept one model deleting and the other
        # reopening.
        assert out["hand"]["gig"] is None and out["hand"]["slot"] is None, out


def test_the_cancellation_blast_stays_off_at_a_hand_booking_venue(
        db, two_venues, monkeypatch):
    """*"Since this venue is using the different process, these blasts
    should not be sent out."*

    The gate is INSIDE `fire_cancelled_gig_blast` (gigs.py ~8203), so this
    watches what the real function DOES rather than whether it was called.
    The first draft of this check monkeypatched the function itself,
    bypassed the gate under test, and reported a blast at both venues --
    verify the harness before its verdict.
    """
    w = two_venues
    from backend.routes.gigs import fire_cancelled_gig_blast
    create_real_table(db, "gig_email_log")

    def _rows():
        return db.execute(
            text("SELECT COUNT(*) FROM gig_email_log")).scalar() or 0

    before = _rows()
    fire_cancelled_gig_blast(db, w["hand_gig"], w["hand_venue"],
                             skip_waitlist_check=True)
    assert _rows() == before, (
        "the cancellation blast ran at a venue_books venue -- its whole "
        "message is 'this date just opened, book it now' and nobody there "
        "can")

    # The other half, so this is not passing because the blast cannot run
    # at all in a fixture database. Same call, same arguments, the ONLY
    # difference being the venue's mode.
    #
    # Observed at `backend.utils.get_venue_timezone_str`, the first thing
    # the function reaches AFTER the mode gate. Cheap and exact: it needs
    # none of the blast's email machinery, and it cannot be reached at all
    # if the gate returned.
    import backend.utils as U
    reached = []
    _real_tz = U.get_venue_timezone_str
    monkeypatch.setattr(U, "get_venue_timezone_str",
                        lambda d, v: reached.append(int(v)) or _real_tz(d, v))
    fire_cancelled_gig_blast(db, w["hand_gig"], w["hand_venue"],
                             skip_waitlist_check=True)
    assert reached == [], (
        "execution continued past the mode gate at the hand-booking venue")
    fire_cancelled_gig_blast(db, w["open_gig"], w["open_venue"],
                             skip_waitlist_check=True)
    assert reached == [w["open_venue"]], (
        "the blast stopped before the mode gate at the artist_books venue "
        "too, so the assertion above proves nothing about the mode -- "
        "verify the harness before its verdict: %s" % reached)


# ── the two defects this file was written to find ───────────────────────

def test_an_act_the_venue_invited_is_not_refused_after_signing(
        db, two_venues, monkeypatch):
    """The 403 that arrived after the signature.

    An act marks availability while approved, the venue revokes the
    approval (the availability row survives on purpose -- somebody who
    answered before losing preferred status must not watch the date
    disappear), the venue picks them anyway, and Finalize sends the offer.
    `respond_to_hold_offer` books that offer; `book_with_contract` used to
    answer "Artist is not approved for this venue" AFTER the act had
    signed.

    2026-11-23, the owner on the approval step that used to follow:
    *"same day approval doesnt apply when venue books themselves."* So
    this now asserts the whole way through -- the act the venue picked is
    booked pending countersign, not parked waiting for the venue to
    approve its own decision.
    """
    from fastapi import HTTPException
    w = two_venues
    _require_contracts(db, w["hand_venue"])
    db.execute(text("""UPDATE venues SET require_same_day_approval = 1
                        WHERE id = :v"""), {"v": w["hand_venue"]})
    db.execute(text("""UPDATE preferred_artists SET status='revoked'
                        WHERE venue_id=:v AND artist_id=:a"""),
               {"v": w["hand_venue"], "a": w["act"]})
    db.commit()
    try:
        out = _book(db, w, "hand", monkeypatch)
    except HTTPException as e:
        pytest.fail("the act the venue hand-picked was refused after "
                    "signing: %s %s" % (e.status_code, e.detail))
    assert out.get("ok") is True, out
    assert not out.get("pending_approval"), (
        "the venue was asked to approve the act it had just picked and "
        "finalized: %s" % out)
    snap = _snapshot(db, w["hand_gig"], w["hand_slot"])
    assert snap["slot"] == {"status": "awaiting_venue_contract",
                            "artist_id": w["act"]}, snap


def test_the_approval_toggle_still_applies_at_an_ordinary_venue(db,
                                                                two_venues,
                                                                monkeypatch):
    """The other half of that decision, and the reason it is a MODE check
    and not a deletion: at an `artist_books` venue the toggle is about
    strangers booking themselves, which is a real thing there.

    Without this the fix above reads as "the approval step was removed",
    and the next person to touch it cannot tell which it was.

    Reached the way it really is: a non-preferred act gets past
    `_run_prebooking_checks` on the gig's blast token (a revoked act
    booking ITSELF is 403'd there and never sees the approval branch at
    all), and the approval branch then does its own preferred lookup.
    """
    w = two_venues
    _require_contracts(db, w["open_venue"])
    db.execute(text("""UPDATE venues SET require_same_day_approval = 1
                        WHERE id = :v"""), {"v": w["open_venue"]})
    db.execute(text("""UPDATE preferred_artists SET status='revoked'
                        WHERE venue_id=:v AND artist_id=:a"""),
               {"v": w["open_venue"], "a": w["act"]})
    db.execute(text("""UPDATE gigs SET radius_blast_token = 'blasttok'
                        WHERE id = :g"""), {"g": w["open_gig"]})
    db.commit()
    out = _book(db, w, "open", monkeypatch)
    assert out.get("pending_approval") is True, (
        "a non-preferred booking at an ordinary venue with the approval "
        "toggle ON must still wait for the venue: %s" % out)
    assert _snapshot(db, w["open_gig"], w["open_slot"])["slot"] == {
        "status": "pending_venue_approval", "artist_id": w["act"]}


def test_nothing_auto_books_at_a_hand_booking_venue(db, two_venues,
                                                     monkeypatch):
    """2026-11-23, the owner: *"artists never auto book with this mode."*

    Pinned as a property of the END STATE rather than of one endpoint: a
    slot at a hand-booking venue only ever leaves `open` because the
    venue invited somebody. Every door an artist can reach is tried here,
    and the slot is re-read after each.
    """
    from fastapi import HTTPException
    from backend.routes.contracts import book_with_contract
    from backend.routes.gigs import book_gig, book_slot
    w = two_venues
    _require_contracts(db, w["hand_venue"])
    calls = [
        lambda: book_slot(w["hand_gig"], w["hand_slot"],
                          _req(artist_id=str(w["act"])),
                          user=types.SimpleNamespace(id=w["act_user"]), db=db),
        lambda: book_gig(w["hand_gig"], _req(artist_id=str(w["act"])),
                         user=types.SimpleNamespace(id=w["act_user"]), db=db),
        lambda: book_with_contract(
            w["hand_gig"],
            {"artist_id": w["act"], "slot_id": w["hand_slot"],
             "signature_name": "The Act", "filled_fields": {}},
            _req(), user=types.SimpleNamespace(id=w["act_user"]), db=db),
    ]
    for i, call in enumerate(calls):
        try:
            out = call()
        except HTTPException as e:
            assert e.status_code in (400, 403, 409), (i, e.status_code)
        except TypeError:
            # A door whose signature differs here is still a door: fall
            # through to the slot assertion rather than skipping it.
            pass
        else:
            assert not (isinstance(out, dict) and out.get("ok")), (i, out)
        snap = _snapshot(db, w["hand_gig"], w["hand_slot"])
        assert snap["slot"] == {"status": "open", "artist_id": None}, (i, snap)
        assert snap["txns"] == [], (i, snap)


def test_a_bogus_hold_token_does_not_stand_the_hold_guard_down(
        db, two_venues, monkeypatch):
    """`book_with_contract`'s guard said "valid hold_token" and tested for
    a non-empty string, so `hold_token: "x"` let an approved-preferred
    artist book a slot on a gig held for somebody else."""
    from fastapi import HTTPException
    w = two_venues
    _require_contracts(db, w["open_venue"])
    db.execute(text("UPDATE gigs SET hold_status='active' WHERE id=:g"),
               {"g": w["open_gig"]})
    db.commit()
    from backend.routes.contracts import book_with_contract
    with pytest.raises(HTTPException) as e:
        book_with_contract(w["open_gig"],
                           {"artist_id": w["act"], "slot_id": w["open_slot"],
                            "signature_name": "The Act", "hold_token": "x",
                            "filled_fields": {}},
                           _req(), user=types.SimpleNamespace(id=w["act_user"]),
                           db=db)
    assert e.value.status_code == 403
    assert "held for another artist" in str(e.value.detail), e.value.detail
    snap = _snapshot(db, w["open_gig"], w["open_slot"])
    assert snap["slot"] == {"status": "open", "artist_id": None}, snap


def test_a_real_hold_token_still_stands_it_down(db, two_venues, monkeypatch):
    """The other half: tightening the guard must not break the act the
    venue actually invited, which is the only way a hand-booking venue
    books anyone."""
    w = two_venues
    _require_contracts(db, w["hand_venue"])
    out = _book(db, w, "hand", monkeypatch)
    assert out["ok"] is True, out
    assert _snapshot(db, w["hand_gig"], w["hand_slot"])["slot"] == {
        "status": "awaiting_venue_contract", "artist_id": w["act"]}


def test_the_invitation_is_verified_against_this_gig_and_this_act(db,
                                                                  two_venues):
    """`hold_invited` is the one definition of "the venue invited this
    act", and a token from ANOTHER gig must not travel."""
    w = two_venues
    db.execute(text("""INSERT INTO gig_waitlist (gig_id,artist_id,source,
                         position,offer_token,offer_sent)
        VALUES (:g,:a,'hold',0,'tok-open',1)"""),
               {"g": w["open_gig"], "a": w["act"]})
    db.commit()
    assert bm.hold_invited(db, w["open_gig"], "tok-open") is True
    assert bm.hold_invited(db, w["open_gig"], "tok-open",
                           artist_id=w["act"]) is True
    assert bm.hold_invited(db, w["hand_gig"], "tok-open") is False, \
        "a token from another gig travelled"
    assert bm.hold_invited(db, w["open_gig"], "tok-open",
                           artist_id=999) is False, \
        "a token authorized an artist it was not issued to"
    assert bm.hold_invited(db, w["open_gig"], "") is False
    db.execute(text("UPDATE gig_waitlist SET offer_declined=1 WHERE gig_id=:g"),
               {"g": w["open_gig"]})
    db.commit()
    assert bm.hold_invited(db, w["open_gig"], "tok-open") is False, \
        "a declined offer still authorized a booking"
