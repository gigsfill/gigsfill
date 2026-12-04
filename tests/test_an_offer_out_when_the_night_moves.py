"""An offer was out when the venue changed the night.

2026-11-27, found by probing the feature rather than from a report, which
is why the whole chain is reproduced here: the symptom was indistinguish-
able from "the act lost the gig", and the truth was a broken pointer.

`update_gig` DELETEs every open slot and re-INSERTs it on every save (the
renumber-by-start_time pass needs them rebuilt). `repoint_picks` keeps a
PICK aimed at its slot through that, and deliberately skipped the
finalized rows -- the acts with an offer already out. Two tests said why:
*"the hold machinery owns it"*. It did not. Nothing in `gig_hold` looked
at the picked slot again between `finalize` and the act's answer, so:

  * the live offer's `picked_slot_id` pointed at a deleted row;
  * `respond_to_hold_offer` validates the acceptance against that id, so
    the act could not accept ANY slot -- the offer was dead and read as
    live on both sides;
  * every artist surface said *"the slot you were offered has already
    been filled"*, of a slot nobody had taken, on a night the venue had
    moved by half an hour;
  * the act holding the offer was told nothing. The acts who had merely
    raised a hand all got the change email.

What this file pins is the three-part answer. The pick FOLLOWS its slot;
the act HEARS what moved on its own slot, with its own Accept and Decline
links, because an offer is already a yes/no with a deadline and needs no
second question; and an offer whose slot is genuinely gone is WITHDRAWN
through `revoke_offer`, with both sides told.

The deliberate non-assertion, for the next reader: the offer is NOT
revoked on an ordinary edit. Killing a live offer because a venue fixed a
typo in an end time is the worse failure, and the act's consent is still
taken against the night as it stands when they answer -- provided they are
told, which is the whole point.
"""
import re

import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl
from backend.services import gig_hold as gh

from tests.test_the_night_moved_under_them import night  # noqa: F401


@pytest.fixture
def no_transport(monkeypatch):
    """Capture the dispatch instead of mailing.

    Patched at `gig_hold._dispatch_template`, which is where every sender
    in `venue_lineup` imports it from, so the assertion is about the real
    call and not a seam built for the test.
    """
    calls = []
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


@pytest.fixture
def offered(db, night, no_transport):
    """The head act holds a live offer for slot 2 of the two-slot night."""
    vl.pick(db, night["venue"], night["gig"], night["head"],
            slot_id=night["slot_head"])
    rep = vl.finalize(db, night["venue"], gig_ids=[night["gig"]],
                      artist_ids=[night["head"]])
    assert rep["sent_count"] == 1, rep
    row = db.execute(
        text("""SELECT offer_token, picked_slot_id, source, finalized_at
                  FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": night["gig"], "a": night["head"]}).mappings().first()
    # Preconditions, asserted rather than assumed: every test below is
    # about a LIVE, hand-picked offer, and one that silently was not would
    # make the lot of them pass vacuously.
    assert row["source"] == "hold" and row["finalized_at"], dict(row)
    assert row["picked_slot_id"] == night["slot_head"], dict(row)
    no_transport.clear()
    return {**night, "token": row["offer_token"]}


def _rewrite(db, gig_id, slots):
    """What `update_gig` does to a night, in its order.

    Snapshot both kinds of pointer, rebuild the open slots with brand-new
    ids, renumber by start_time, re-aim, commit, then notify. The real
    endpoints' wiring is asserted separately, at the bottom.

    `slots` is a list of `(start, end, pay, band_formats)`.
    """
    picks_before = vl.picks_by_slot_number(db, gig_id)
    offers_before = vl.live_offers_by_slot_number(db, gig_id)
    db.execute(text("DELETE FROM gig_slots WHERE gig_id=:g AND status='open'"),
               {"g": gig_id})
    n = db.execute(text("SELECT COALESCE(MAX(slot_number),0) FROM gig_slots "
                        "WHERE gig_id=:g"), {"g": gig_id}).scalar() + 1
    for s in slots:
        db.execute(text("""INSERT INTO gig_slots
            (gig_id, slot_number, start_time, end_time, pay, status,
             artist_type, band_formats, styles, repertoire)
            VALUES (:g,:n,:s,:e,:p,'open','Live Band',:bf,'Rock','')"""),
            {"g": gig_id, "n": n, "s": s[0], "e": s[1], "p": s[2],
             "bf": s[3]})
        n += 1
    rows = db.execute(text("SELECT id FROM gig_slots WHERE gig_id=:g "
                           "ORDER BY start_time ASC"), {"g": gig_id}).fetchall()
    for i, r in enumerate(rows, 1):
        db.execute(text("UPDATE gig_slots SET slot_number=:i WHERE id=:s"),
                   {"i": i, "s": r[0]})
    vl.repoint_picks(db, gig_id, picks_before)
    vl.repoint_live_offers(db, gig_id, offers_before)
    db.commit()
    return vl.notify_offers_of_edit(db, gig_id, offers_before)


#: The night as it starts: slot 1 is 20:00-21:00 for a Duo/Trio, slot 2
#: is 21:30-23:00 at $400 for a Full Band -- the one on offer.
SAME = [("20:00", "21:00", 150, "Duo,Trio"),
        ("21:30", "23:00", 400, "Full Band")]
MOVED = [("20:00", "21:00", 150, "Duo,Trio"),
         ("22:00", "23:59", 400, "Full Band")]


def _offer_row(db, night_):
    return db.execute(
        text("""SELECT source, finalized_at, picked_slot_id, offer_token,
                       offer_declined, picked_at
                  FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": night_["gig"], "a": night_["head"]}).mappings().first()


def _slot(db, gig_id, number):
    return db.execute(
        text("""SELECT id, start_time, end_time, pay FROM gig_slots
                 WHERE gig_id = :g AND slot_number = :n"""),
        {"g": gig_id, "n": number}).mappings().first()


def _of_key(calls, key):
    return [c for c in calls if c["key"] == key]


# ── the pick follows its slot ────────────────────────────────────────────

def test_a_live_offer_is_re_aimed_at_the_slot_holding_its_number(
        db, offered, no_transport):
    """The defect itself. Before this, `picked_slot_id` kept pointing at
    the deleted row and no number anywhere said so."""
    old_id = _offer_row(db, offered)["picked_slot_id"]
    _rewrite(db, offered["gig"], MOVED)
    new_slot = _slot(db, offered["gig"], 2)
    row = _offer_row(db, offered)
    assert int(new_slot["id"]) != int(old_id), (
        "the rewrite did not give the slot a new id, so this test proves "
        "nothing -- the whole defect is that the ids all change")
    assert int(row["picked_slot_id"]) == int(new_slot["id"]), dict(row)


def test_the_act_can_still_accept_the_slot_it_was_offered(db, offered,
                                                          no_transport):
    """The consequence that matters: a dangling pick made every slot
    un-acceptable, so the offer was dead while both sides read it as
    live."""
    _rewrite(db, offered["gig"], MOVED)
    slots, picked, why = gh.offered_slots(db, offered["gig"],
                                          offered["head"],
                                          token=offered["token"])
    assert why is None, why
    assert [int(s["id"]) for s in slots] == [int(_slot(
        db, offered["gig"], 2)["id"])], slots
    assert int(picked) == int(_slot(db, offered["gig"], 2)["id"])


def test_the_other_slot_is_still_not_on_offer(db, offered, no_transport):
    """Re-aiming must not widen the offer. A venue's pick is binding on
    every screen (2026-11-25d), and an edit is not a loophole in it."""
    _rewrite(db, offered["gig"], MOVED)
    slots, _p, _w = gh.offered_slots(db, offered["gig"], offered["head"],
                                     token=offered["token"])
    numbers = {int(s["slot_number"]) for s in slots}
    assert numbers == {2}, numbers


def test_an_edit_that_rebuilds_the_slots_identically_still_re_aims(
        db, offered, no_transport):
    """`update_gig` rebuilds on every save whether anything moved or not,
    so the ids churn even on a no-op edit. The pick has to survive that
    too -- and nobody should be emailed about it."""
    _rewrite(db, offered["gig"], SAME)
    row = _offer_row(db, offered)
    assert int(row["picked_slot_id"]) == int(
        _slot(db, offered["gig"], 2)["id"]), dict(row)
    assert no_transport == [], no_transport


# ── the act hears what moved on ITS slot ─────────────────────────────────

def test_the_act_holding_the_offer_is_told_the_night_moved(db, offered,
                                                           no_transport):
    out = _rewrite(db, offered["gig"], MOVED)
    assert out["told"] == 1 and out["artist_ids"] == [offered["head"]], out
    sent = _of_key(no_transport, "venue_offer_night_changed")
    assert len(sent) == 1, no_transport


def test_the_email_names_the_old_set_time_and_the_new_one(db, offered,
                                                          no_transport):
    _rewrite(db, offered["gig"], MOVED)
    v = _of_key(no_transport, "venue_offer_night_changed")[0]["vars"]
    assert "9:30 PM" in v["what_changed"], v["what_changed"]
    assert "11:00 PM" in v["what_changed"], v["what_changed"]
    assert "10:00 PM" in v["what_changed"], v["what_changed"]
    assert "11:59 PM" in v["what_changed"], v["what_changed"]


def test_the_email_carries_the_offers_own_accept_and_decline_links(
        db, offered, no_transport):
    """Not the reaffirm links. An act holding an offer already has a yes
    and a no with a deadline behind them; handing it a second question
    would be two live answers to one night."""
    _rewrite(db, offered["gig"], MOVED)
    v = _of_key(no_transport, "venue_offer_night_changed")[0]["vars"]
    assert v["accept_url"].endswith("/hold/respond/" + offered["token"])
    assert v["decline_url"].endswith("/hold/decline/" + offered["token"])
    assert "still_ok_url" not in v and "cannot_play_url" not in v, v


def test_the_email_shows_the_slot_as_it_now_stands(db, offered,
                                                   no_transport):
    """The detail table is the NEW time, not the one the act was offered.
    Naming the change in prose and then printing the old table underneath
    it is the shape of this bug that a sentence alone would not catch."""
    _rewrite(db, offered["gig"], MOVED)
    v = _of_key(no_transport, "venue_offer_night_changed")[0]["vars"]
    rows = v["slots_table_rows"]
    assert "10:00 PM" in rows and "11:59 PM" in rows, rows
    assert "9:30 PM" not in rows, rows


def test_a_pay_cut_under_a_live_offer_is_named(db, offered, no_transport):
    """The offer email states a figure. A venue can cut it while the offer
    is out, and the availability notice's night-shape has no pay in it at
    all -- an availability is not about money and an offer is."""
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio"),
                                  ("21:30", "23:00", 200, "Full Band")])
    sent = _of_key(no_transport, "venue_offer_night_changed")
    assert len(sent) == 1, no_transport
    what = sent[0]["vars"]["what_changed"]
    assert "$400" in what and "$200" in what, what


def test_pay_becoming_tbd_is_named_rather_than_read_as_zero(db, offered,
                                                            no_transport):
    """`pay` has three states and `float(x or 0)` collapses two of them
    (CLAUDE.md). An offer that was $400 and is now to-be-confirmed has
    changed; a figure of 0 would be a charity night, which is different
    again."""
    _rewrite(db, offered["gig"], MOVED)
    no_transport.clear()
    db.execute(text("UPDATE gig_slots SET pay = NULL WHERE gig_id = :g "
                    "AND slot_number = 2"), {"g": offered["gig"]})
    db.commit()
    before = {offered["head"]: {"number": 2, "start": "22:00",
                                "end": "23:59", "pay": 400}}
    out = vl.notify_offers_of_edit(db, offered["gig"], before)
    assert out["told"] == 1, out
    what = _of_key(no_transport, "venue_offer_night_changed")[0]["vars"][
        "what_changed"]
    assert "to be confirmed" in what.lower(), what


def test_a_change_to_a_slot_this_act_was_not_offered_tells_it_nothing(
        db, offered, no_transport):
    """Per act and per SLOT, not per night. A venue that re-times the
    opener has changed nothing for the act holding the headline, and
    mailing it anyway teaches both of them to ignore the next one."""
    out = _rewrite(db, offered["gig"], [("19:00", "20:30", 150, "Duo,Trio"),
                                        ("21:30", "23:00", 400, "Full Band")])
    assert out["told"] == 0, out
    assert _of_key(no_transport, "venue_offer_night_changed") == []


def test_saving_twice_tells_the_act_once(db, offered, no_transport):
    """A venue double-clicking Save compares the new shape against itself.
    The same idempotency rule `_what_changed` has, and for the same
    reason: a ledger row keyed on the change would suppress the venue's
    NEXT real edit."""
    _rewrite(db, offered["gig"], MOVED)
    assert len(_of_key(no_transport, "venue_offer_night_changed")) == 1
    out = _rewrite(db, offered["gig"], MOVED)
    assert out["told"] == 0, out
    assert len(_of_key(no_transport, "venue_offer_night_changed")) == 1


def test_the_deadline_in_the_email_is_the_offers_own(db, offered,
                                                     no_transport):
    """Read off the ROW, never off `gigs.hold_offer_window_hours`. The
    literal "24 hours" outlived the fixed window in four places because a
    sentence is not a code path (CLAUDE.md)."""
    db.execute(text("UPDATE gig_waitlist SET offer_expires_at = "
                    "datetime('now', '+168 hours') WHERE gig_id = :g "
                    "AND artist_id = :a"),
               {"g": offered["gig"], "a": offered["head"]})
    db.execute(text("UPDATE gigs SET hold_offer_window_hours = 24 "
                    "WHERE id = :g"), {"g": offered["gig"]})
    db.commit()
    _rewrite(db, offered["gig"], MOVED)
    v = _of_key(no_transport, "venue_offer_night_changed")[0]["vars"]
    assert v["time_left_label"] == "1 week", v["time_left_label"]
    assert "24 hours" not in v["time_left_label"]


def test_the_body_declares_nothing_the_sender_does_not_supply(
        db, offered, no_transport):
    """A body naming a variable the sender omits mails a literal
    `{{tag}}` to a real inbox (CLAUDE.md). Both directions, because a
    sender supplying more than the body asks for is how a hint drifts."""
    from backend.email_templates import TEMPLATES
    _rewrite(db, offered["gig"], MOVED)
    v = _of_key(no_transport, "venue_offer_night_changed")[0]["vars"]
    t = TEMPLATES["venue_offer_night_changed"]
    declared = set(re.findall(r"\{\{([a-z_]+)\}\}",
                              t["body"] + " " + t["subject"]))
    missing = declared - set(v)
    assert not missing, "the body names %s and the sender supplies none " \
        "of it" % sorted(missing)


def test_the_venue_is_told_its_edit_re_asked_the_act(db, offered,
                                                     no_transport):
    """An offer the venue believed settled is a question again, and that
    changes whether it waits. In-app only, deliberately -- the venue is
    the one who just pressed Save."""
    _rewrite(db, offered["gig"], MOVED)
    rows = db.execute(
        text("""SELECT n.title, n.message FROM notifications n
                 JOIN venues v ON v.user_id = n.user_id
                WHERE v.id = :vid"""),
        {"vid": offered["venue"]}).mappings().all()
    assert rows, "the venue was told nothing"
    assert any("Headline Act" in (r["title"] or "") for r in rows), \
        [dict(r) for r in rows]
    assert not [c for c in no_transport
                if c["to"].startswith("az@")], no_transport


# ── an offer whose slot is GONE ──────────────────────────────────────────

def test_a_removed_slot_ends_the_offer_instead_of_dangling_it(
        db, offered, no_transport):
    """The venue deleted the slot the offer was for. There is nothing to
    re-aim at, and leaving the id pointing at a deleted row is what made
    the offer dead-but-live."""
    out = _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    assert out["withdrawn"] == 1, out
    row = _offer_row(db, offered)
    assert row["source"] == "availability", dict(row)
    assert row["offer_token"] is None, dict(row)
    assert not row["finalized_at"], dict(row)


def test_a_stranded_offer_drops_its_pick_so_the_venue_can_choose_again(
        db, offered, no_transport):
    """And only AFTER the revoke has made the row an availability.
    `picked_slot_id IS NULL` means something on a `source='hold'` row --
    it is the rotation hold, the kind that may take any matching slot --
    so clearing it there would convert a hand-picked offer into an open
    one. On an availability it is unambiguous, and a pick aimed at a
    deleted row is one `_why_not_sendable` would refuse by name forever.
    """
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    row = _offer_row(db, offered)
    assert row["picked_slot_id"] is None and row["picked_at"] is None, dict(row)


def test_the_act_is_told_why_and_not_that_the_venue_changed_its_mind(
        db, offered, no_transport):
    """`venue_offer_revoked` says the venue took the offer back and may
    re-send it, which is true of the button and false here."""
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    sent = _of_key(no_transport, "venue_offer_slot_gone")
    assert len(sent) == 1, [c["key"] for c in no_transport]
    assert _of_key(no_transport, "venue_offer_revoked") == []
    why = sent[0]["vars"]["why_ended"]
    assert "no longer part of that night" in why, why


def test_the_venue_is_emailed_that_its_offer_has_ended(db, offered,
                                                       no_transport):
    """Email as well as in-app, unlike the moved-night notice: the sweep
    finds this state days after the venue last looked, and a badge alone
    would let a night it believes is settled run out empty."""
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    sent = _of_key(no_transport, "hold_offer_slot_gone_venue")
    assert sent, [c["key"] for c in no_transport]
    assert sent[0]["to"] == "az@t.test", sent[0]["to"]
    assert "Headline Act" in sent[0]["vars"]["artist_name"]


@pytest.mark.parametrize("key", ["venue_offer_slot_gone",
                                 "hold_offer_slot_gone_venue"])
def test_both_withdrawal_bodies_get_every_variable_they_declare(
        db, offered, no_transport, key):
    from backend.email_templates import TEMPLATES
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    sent = _of_key(no_transport, key)
    assert sent, [c["key"] for c in no_transport]
    t = TEMPLATES[key]
    declared = set(re.findall(r"\{\{([a-z_]+)\}\}",
                              t["body"] + " " + t["subject"]))
    declared -= {"band_formats", "repertoire"}   # optional {{#sections}}
    missing = declared - set(sent[0]["vars"])
    assert not missing, sorted(missing)


def test_a_withdrawn_offer_releases_the_night(db, offered, no_transport):
    """`hold_status='active'` keeps the platform from broadcasting a night
    whose line-up is being decided. With no offer left there is nothing to
    protect, and leaving it set keeps the gig out of its own blasts for
    nothing. Through `revoke_offer`, which already decides this."""
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                      {"g": offered["gig"]}).scalar() == "active"
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                      {"g": offered["gig"]}).scalar() in (None, "")


# ── the paths no editor touches: the sweep ───────────────────────────────

def test_the_sweep_ends_an_offer_whose_slot_somebody_else_booked(
        db, offered, no_transport):
    """No editor runs here. Another act takes the slot through the blast
    or a direct booking, and until 2026-11-27 the offer simply sat there:
    `respond_to_hold_offer` refused it, the act learned by opening its
    email days later, and the venue's board went on saying "offer out, 18
    hours left" on a night nobody could take."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": offered["open"], "s": offered["slot_head"]})
    db.commit()
    out = gh._sweep_stale_picked_slots(db)
    assert out["withdrawn"] == 1, out
    assert _of_key(no_transport, "venue_offer_slot_gone"), \
        [c["key"] for c in no_transport]
    why = _of_key(no_transport, "venue_offer_slot_gone")[0]["vars"]["why_ended"]
    assert "somebody else" in why, why


def test_the_sweep_ends_an_offer_on_a_slot_the_venue_re_typed(
        db, offered, no_transport):
    db.execute(text("""UPDATE gig_slots SET band_formats = 'Solo'
                        WHERE id = :s"""), {"s": offered["slot_head"]})
    db.commit()
    assert gh._sweep_stale_picked_slots(db)["withdrawn"] == 1
    why = _of_key(no_transport, "venue_offer_slot_gone")[0]["vars"]["why_ended"]
    assert "no longer matches" in why, why


def test_the_sweep_leaves_a_healthy_offer_completely_alone(
        db, offered, no_transport):
    """The anti-vacuity half. A sweep that withdrew everything would pass
    both tests above and destroy the feature."""
    out = gh._sweep_stale_picked_slots(db)
    assert out["withdrawn"] == 0 and out["checked"] == 1, out
    row = _offer_row(db, offered)
    assert row["source"] == "hold" and row["offer_token"] == offered["token"]
    assert no_transport == [], no_transport


def test_the_sweep_does_not_touch_an_offer_the_act_already_accepted(
        db, offered, no_transport):
    """An accepted offer is a booking, cancelled through the booking's own
    door so the money and the contract go with it. The slot reads as
    un-offerable the moment it is booked, so this is the race the
    withdrawal must refuse -- and `revoke_offer` already does."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": offered["head"], "s": offered["slot_head"]})
    db.commit()
    assert gh._sweep_stale_picked_slots(db)["withdrawn"] == 0
    row = _offer_row(db, offered)
    assert row["source"] == "hold", dict(row)
    assert no_transport == [], no_transport


def test_the_sweep_leaves_a_lapsed_offer_to_the_expiry_arm(db, offered,
                                                           no_transport):
    """An offer past its deadline is the expiry sweep's: it declines the
    row and advances. Withdrawing it here would mail the act a reason for
    something that had already happened to it."""
    db.execute(text("UPDATE gig_waitlist SET offer_expires_at = "
                    "datetime('now','-1 hour') WHERE gig_id = :g "
                    "AND artist_id = :a"),
               {"g": offered["gig"], "a": offered["head"]})
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": offered["open"], "s": offered["slot_head"]})
    db.commit()
    out = gh._sweep_stale_picked_slots(db)
    assert out["checked"] == 0 and out["withdrawn"] == 0, out
    assert no_transport == [], no_transport


def test_the_sweep_ignores_a_rotation_hold(db, night, no_transport):
    """`picked_slot_id IS NULL` on a `source='hold'` row is the OTHER kind
    of offer -- "you are next, choose a slot" -- which may take any slot
    it matches and has no pick to go stale."""
    db.execute(text("""UPDATE gig_waitlist
                          SET source = 'hold', offer_sent = 1,
                              offer_expires_at = datetime('now','+5 hours'),
                              offer_token = 'rot123'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": night["gig"], "a": night["head"]})
    db.commit()
    out = gh._sweep_stale_picked_slots(db)
    assert out["checked"] == 0, out
    assert db.execute(text("""SELECT source FROM gig_waitlist
                               WHERE gig_id=:g AND artist_id=:a"""),
                      {"g": night["gig"], "a": night["head"]}
                      ).scalar() == "hold"


def test_the_sweep_runs_inside_the_hourly_hold_pass(db, offered,
                                                    monkeypatch):
    """Wired, not just written. The function existing and nothing calling
    it is the shape of a green suite that proves nothing (CLAUDE.md)."""
    seen = []
    monkeypatch.setattr(gh, "_sweep_stale_picked_slots",
                        lambda d: seen.append(1) or {"withdrawn": 0})
    gh.process_hold_offers(db)
    assert seen, "process_hold_offers never swept the stale picks"


# ── the reason is honest, and said in one place ──────────────────────────

def test_a_night_rewritten_is_not_reported_as_a_slot_somebody_took(
        db, offered):
    """The sentence the act used to get. `gone` exists so this one cannot
    be said of a slot nobody has booked."""
    db.execute(text("DELETE FROM gig_slots WHERE id = :s"),
               {"s": offered["slot_head"]})
    db.commit()
    _s, _p, why = gh.offered_slots(db, offered["gig"], offered["head"],
                                   token=offered["token"])
    assert why == "gone", why
    msg = gh.picked_slot_message(why)
    assert "changed this night" in msg, msg
    assert "taken" not in msg.split(".")[0], msg


def test_a_slot_that_really_was_taken_still_says_so(db, offered):
    """The other side of that split -- an over-correction that called
    everything a rewrite would be the same bug mirrored."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": offered["open"], "s": offered["slot_head"]})
    db.commit()
    _s, _p, why = gh.offered_slots(db, offered["gig"], offered["head"],
                                   token=offered["token"])
    assert why == "filled", why
    assert "taken" in gh.picked_slot_message(why)


def test_the_venue_panel_says_an_offer_cannot_be_accepted(db, offered):
    """An accurate clock stating the opposite of the truth is the worst
    shape this panel can take: "offer out, 24 hours left" on a slot the
    server refuses."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": offered["open"], "s": offered["slot_head"]})
    db.commit()
    rows = vl.offers_for_gig(db, offered["gig"])
    mine = [r for r in rows if r["artist_id"] == offered["head"]][0]
    assert mine["state"] == "out", mine
    assert mine["picked_unavailable"] == "filled", mine


def test_the_venue_panel_says_nothing_when_the_offer_is_fine(db, offered):
    rows = vl.offers_for_gig(db, offered["gig"])
    mine = [r for r in rows if r["artist_id"] == offered["head"]][0]
    assert mine["picked_unavailable"] is None, mine


# ── the collision that nearly shipped ───────────────────────────────────

def test_the_pay_reader_does_not_shadow_the_money_formatter(db):
    """`_slot_pay_figure` was first written as `_money`, which is the name
    of an existing module-level function. The last definition wins, so
    every caller of the real one -- the availability nudge's slot rows --
    went through `html.escape(None)` and the whole notice died.

    Pinned by behavior rather than by name: `_money` must keep answering
    for pay TEXT, including the TBD word, and the new reader must keep
    answering None for a column that holds no figure.
    """
    from backend.services import gig_pay as _gp
    assert vl._money("150") == "$150"
    assert vl._money("$150") == "$150"
    assert vl._money(_gp.PAY_TBD) == _gp.PAY_TBD
    assert vl._money(None) == _gp.PAY_TBD
    assert vl._slot_pay_figure(None) is None
    assert vl._slot_pay_figure("") is None
    assert vl._slot_pay_figure(400) == "$400"
    assert vl._slot_pay_figure(0) == "$0"


# ── every editor that moves a night is wired ────────────────────────────

def _routes():
    with open("backend/routes/gigs.py") as f:
        return f.read()


def _fn(src, name):
    """A function's body, sliced to braces rather than to the next `def`
    (CLAUDE.md): a def-to-def slice swallows the next function or stops
    short of a nested one."""
    m = re.search(r"^def %s\(" % re.escape(name), src, re.M)
    assert m, "no function named %s" % name
    rest = src[m.start():]
    nxt = re.search(r"^(def |@router\.)", rest[1:], re.M)
    return rest[:nxt.start()] if nxt else rest


#: Derived, not typed -- `test_the_registry_is_still_the_whole_list` in
#: `test_the_night_moved_under_them.py` rebuilds this same list from the
#: source, so an editor added later joins it on its own.
from tests.test_the_night_moved_under_them import TIME_WRITERS  # noqa: E402


@pytest.mark.parametrize("name", TIME_WRITERS)
def test_every_editor_snapshots_the_offers_before_it_writes(name):
    body = _fn(_routes(), name)
    assert re.search(r"_vl\.live_offers_by_slot_numbers?\(", body), (
        "%s re-times a night without first recording the slot each offer "
        "out is for -- the act holding one is then never told" % name)


@pytest.mark.parametrize("name", TIME_WRITERS)
def test_every_editor_tells_the_offers_after_it_commits(name):
    body = _fn(_routes(), name)
    m = re.search(r"_vl\.notify_offers_of_edits?\(", body)
    assert m, "%s never tells the acts holding offers" % name
    commits = [c.start() for c in re.finditer(r"db\.commit\(\)", body)]
    assert commits and m.start() > commits[-1], (
        "%s notifies before its last commit -- the act would be told "
        "about a change that could still roll back" % name)


@pytest.mark.parametrize("name", TIME_WRITERS)
def test_an_editor_that_rebuilds_slots_re_aims_what_pointed_at_them(name):
    """Only the editors that DELETE slot rows need the re-aim: one of the
    four UPDATEs them in place, where every id survives. Keyed off what
    the function actually does, so a rewrite added to the in-place editor
    later cannot quietly skip it."""
    body = _fn(_routes(), name)
    if not re.search(r"DELETE FROM gig_slots", body):
        return
    assert re.search(r"_vl\.repoint_live_offers(_all)?\(", body), (
        "%s rebuilds the slot rows, so every id changes -- a live offer's "
        "picked_slot_id is left pointing at a deleted row" % name)
    assert re.search(r"_vl\.repoint_picks(_all)?\(", body), (
        "%s rebuilds the slot rows without re-aiming the picks" % name)


# ── the bodies actually render ──────────────────────────────────────────

@pytest.mark.parametrize("key,setup", [
    ("venue_offer_night_changed", "moved"),
    ("venue_offer_slot_gone", "gone"),
    ("hold_offer_slot_gone_venue", "gone"),
])
def test_the_body_renders_with_nothing_left_showing(db, offered,
                                                     no_transport, key,
                                                     setup):
    """Through `gig_hold._render`, the renderer that actually sends these.

    Two failures only the rendered output shows, and the variable-coverage
    tests above cannot: a leftover `{{tag}}` (which mails as those
    characters) and a composed-HTML value that got escaped on the way
    through (which mails as `&lt;tr&gt;`). `slots_table_rows` is on the
    shared allowlist in `email_html_safe` for exactly that reason, and
    the whole point of that allowlist is that the four renderers kept
    drifting over which keys belong on it.
    """
    from backend.email_templates import TEMPLATES
    if setup == "moved":
        _rewrite(db, offered["gig"], MOVED)
    else:
        _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    sent = _of_key(no_transport, key)
    assert sent, [c["key"] for c in no_transport]
    v = sent[0]["vars"]
    t = TEMPLATES[key]
    out = gh._render(t["subject"], v) + gh._render(t["body"], v)
    assert not re.findall(r"\{\{[^}]*\}\}", out), re.findall(
        r"\{\{[^}]*\}\}", out)
    assert not re.findall(r"\{[#/][a-z_]+\}", out), "a section marker " \
        "survived -- the renderer makes ONE pass and does not nest"
    assert "&lt;tr" not in out and "&lt;a " not in out, \
        "composed HTML was escaped on the way through"


def test_the_subjects_are_plain_text_not_html(db, offered, no_transport):
    """`msg['Subject'] = subject` is a plain header, so an HTML entity in a
    subject arrives as its own characters. The first draft of the venue
    one said `{{artist_name}}&rsquo;s`, and finding it turned up two LIVE
    templates with `&#11088;` where a star was meant -- both review asks,
    which ride every settlement email. The general guard is in
    `tests/test_email_template_editor.py`; this is the local one.
    """
    from backend.email_templates import TEMPLATES
    for key in ("venue_offer_night_changed", "venue_offer_slot_gone",
                "hold_offer_slot_gone_venue"):
        subj = TEMPLATES[key]["subject"]
        assert not re.search(r"&[a-zA-Z]{2,8};|&#\d{2,6};", subj), (key, subj)


def test_the_venue_withdrawal_names_all_four_axes(db, offered,
                                                   no_transport):
    """A template naming a Lineup row must name Repertoire too (CLAUDE.md,
    and `tests/test_repertoire.py` enforces it platform-wide) -- and the
    sender has to supply it, or the row silently disappears instead of
    mailing a literal tag, which is the quieter half of that rule."""
    _rewrite(db, offered["gig"], [("20:00", "21:00", 150, "Duo,Trio")])
    v = _of_key(no_transport, "hold_offer_slot_gone_venue")[0]["vars"]
    for axis in ("artist_type", "band_formats", "repertoire"):
        assert axis in v, (axis, sorted(v))


# ── and the two sides of the reason agree, in a browser ─────────────────

def test_the_reason_table_is_one_list_in_a_browser():
    """Drives `tests/js/the_offered_slot_reason_is_one_list.js`.

    The Python half answers the server's refusals and the JS half draws
    the two artist panels, so a reason only one side knows about is a
    surface that says the wrong thing with total confidence -- which is
    exactly what "already been filled" was for a night the venue had
    merely re-timed. That suite loads the real `gf-lineup-row.js` into
    jsdom and compares its three sentences against
    `gig_hold._PICKED_SLOT_MESSAGES` value by value.
    """
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/the_offered_slot_reason_is_one_list.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "checks passed" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr


# ── the venue took the whole date away ──────────────────────────────────
#
# 2026-11-27, the owner: *"yes if venue deletes date, artist needs to be
# notified"*. `cleanup_hold_records` had invalidated in-flight offers
# since the Jun 2026 audit, for the stale-Accept-link reason its own
# docstring gives -- so the code knew an offer was in flight and the act
# holding it was the one party never told.

def _booked_count(db, gig_id):
    return db.execute(text("""SELECT COUNT(*) FROM gig_slots
                               WHERE gig_id = :g AND status = 'booked'"""),
                      {"g": gig_id}).scalar()


def test_deleting_the_gig_tells_the_act_holding_an_offer(db, offered,
                                                         no_transport):
    """Through `delete_gig_completely`, which is the one function all eight
    venue-side delete paths go through -- the series shrink, Delete
    Recurring and the venue UI's Cancel Gig among them. Hooked there
    rather than at the eight, which is the lesson CLAUDE.md draws from the
    three cancellation endpoints."""
    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(db, offered["gig"])
    db.commit()
    sent = _of_key(no_transport, "venue_offer_date_removed")
    assert len(sent) == 1, [c["key"] for c in no_transport]
    assert sent[0]["to"] == "head@t.test", sent[0]["to"]
    assert "off its calendar" in sent[0]["vars"]["why_ended"]


def test_the_email_goes_out_before_the_rows_it_describes(db, offered,
                                                         no_transport):
    """Everything the body says -- the date, the venue, the act's axes --
    is read off rows the caller is about to delete. Composing it
    afterwards gets an empty dict and an email naming nothing, which is
    the quiet version of this bug rather than a fix for it."""
    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(db, offered["gig"])
    db.commit()
    v = _of_key(no_transport, "venue_offer_date_removed")[0]["vars"]
    assert v["date"] and "2099" in v["date"], v
    assert v["venue_name"] == "Roster Room", v
    assert v["artist_name"] == "Headline Act", v
    assert v.get("artist_type") == "Live Band", v
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                      {"g": offered["gig"]}).scalar() == 0


def test_the_email_carries_no_link_to_the_gig_that_was_just_deleted(db):
    """A "See This Date" button would 404. A dead link is the shape of the
    failure this email exists to end, so the body links the act's calendar
    and nothing else -- and `{{gig_id}}` is not among its variables."""
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["venue_offer_date_removed"]["body"]
    assert "{{gig_id}}" not in body, "a link to the deleted gig"
    assert "open_gig" not in body, "a link to the deleted gig"
    assert "artist_id={{artist_id}}" in body, "no way back to the calendar"


def test_cancelling_the_gig_tells_them_too_and_says_cancelled(db, offered,
                                                               no_transport):
    """The other door: the cancel paths keep the gig row and wind the
    offers down through `cleanup_hold_records`."""
    from backend.services.gig_cleanup import cleanup_hold_records
    cleanup_hold_records(db, offered["gig"])
    db.commit()
    sent = _of_key(no_transport, "venue_offer_date_removed")
    assert len(sent) == 1, [c["key"] for c in no_transport]
    assert "cancelled that date" in sent[0]["vars"]["why_ended"]


def test_the_cancel_path_keeps_the_rows_it_winds_down(db, offered,
                                                      no_transport):
    """The cancel path keeps the gig row AND its waitlist rows -- the
    offers are marked consumed, for audit history, not deleted.

    This is the behavior the removed `delete_rows=True` mode would have
    broken. It was documented as being for "full-gig delete paths" and
    nothing ever called it, because that path is `delete_gig_completely`,
    which runs those same two DELETEs itself and drops the gig row that
    `hold_status` lives on. Pinned by behavior rather than by asserting
    the flag is gone, so a re-added one fails here on what it does.
    """
    from backend.services.gig_cleanup import cleanup_hold_records
    cleanup_hold_records(db, offered["gig"])
    db.commit()
    row = db.execute(
        text("""SELECT offer_declined, offer_expires_at FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a AND source = 'hold'"""),
        {"g": offered["gig"], "a": offered["head"]}).mappings().first()
    assert row is not None, "the cancel path deleted the audit row"
    assert row["offer_declined"] == 1, dict(row)
    assert row["offer_expires_at"], "the offer was not expired"
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                      {"g": offered["gig"]}).scalar() is None
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                      {"g": offered["gig"]}).scalar() == 1


def test_an_act_booked_on_the_same_night_is_not_told_twice(db, offered,
                                                            no_transport):
    """A multi-slot night can have one act booked on one slot and holding
    an offer on another. The cancellation email already tells a BOOKED act
    the night is off, and two emails saying that is one too many. This
    notice is for the act whose only connection to the night is an offer
    nobody has answered."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": offered["head"], "s": offered["slot_open"]})
    db.commit()
    assert _booked_count(db, offered["gig"]) == 1
    from backend.services.gig_cleanup import cleanup_hold_records
    cleanup_hold_records(db, offered["gig"])
    db.commit()
    assert _of_key(no_transport, "venue_offer_date_removed") == [], \
        "the booked act got the offer notice as well as its cancellation"


def test_an_answered_offer_is_not_told_the_date_went(db, offered,
                                                      no_transport):
    """A declined offer has nothing left to withdraw, and an act that said
    no does not need chasing about a night it turned down."""
    db.execute(text("""UPDATE gig_waitlist SET offer_declined = 1
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": offered["gig"], "a": offered["head"]})
    db.commit()
    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(db, offered["gig"])
    db.commit()
    assert _of_key(no_transport, "venue_offer_date_removed") == []


def test_a_night_with_no_offer_out_costs_one_read_and_mails_nobody(
        db, night, no_transport):
    """Every venue on the platform deletes gigs; almost none of them has an
    offer out on the one being deleted."""
    from backend.services import venue_lineup as _vl
    out = _vl.notify_offers_date_removed(db, night["gig"])
    assert out == {"told": 0, "reason": "no offer was out"}, out
    assert no_transport == [], no_transport


def test_the_notice_cannot_break_the_delete(db, offered, monkeypatch):
    """It runs inside a delete the venue has already triggered. A failure
    to describe an email must not leave a half-deleted gig."""
    from backend.services import venue_lineup as _vl
    monkeypatch.setattr(_vl, "_notify_offers_date_removed",
                        lambda *a, **k: 1 / 0)
    out = _vl.notify_offers_date_removed(db, offered["gig"])
    assert out["told"] == 0 and "error" in out, out
    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(db, offered["gig"])
    db.commit()
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                      {"g": offered["gig"]}).scalar() == 0


def test_the_in_app_line_is_not_stamped_with_the_doomed_gig(db, offered,
                                                             no_transport):
    """`delete_gig_completely` runs `DELETE FROM notifications WHERE
    gig_id = :gid`, so a notification stamped with it would be written and
    deleted microseconds later by the same call that triggered it."""
    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(db, offered["gig"])
    db.commit()
    rows = db.execute(
        text("""SELECT n.gig_id, n.venue_id, n.title FROM notifications n
                 WHERE n.artist_id = :a
                   AND n.notification_type = 'offer_revoked'"""),
        {"a": offered["head"]}).mappings().all()
    assert rows, "the in-app line did not survive its own delete"
    assert all(r["gig_id"] is None for r in rows), [dict(r) for r in rows]
    assert all(r["venue_id"] == offered["venue"] for r in rows)


def test_the_old_link_says_cancelled_not_you_already_answered(db, offered):
    """`cleanup_hold_records` winds a cancelled night down by setting
    `offer_declined = 1`, so the act clicking its link was told *"You
    already responded to this offer"* -- which it never did."""
    from backend.services.gig_cleanup import cleanup_hold_records
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": offered["gig"]})
    cleanup_hold_records(db, offered["gig"])
    db.commit()
    out = gh.respond_to_hold_offer(db, token=offered["token"],
                                   action="accept")
    assert out["ok"] is False, out
    assert "cancelled by the venue" in out["message"], out
    assert "already responded" not in out["message"], out


def test_the_date_removed_body_renders_clean(db, offered, no_transport):
    from backend.email_templates import TEMPLATES
    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(db, offered["gig"])
    db.commit()
    v = _of_key(no_transport, "venue_offer_date_removed")[0]["vars"]
    t = TEMPLATES["venue_offer_date_removed"]
    out = gh._render(t["subject"], v) + gh._render(t["body"], v)
    assert not re.findall(r"\{\{[^}]*\}\}", out), re.findall(
        r"\{\{[^}]*\}\}", out)
    assert not re.findall(r"\{[#/][a-z_]+\}", out), out[:200]
    assert not re.search(r"&[a-zA-Z]{2,8};|&#\d{2,6};",
                         gh._render(t["subject"], v))
