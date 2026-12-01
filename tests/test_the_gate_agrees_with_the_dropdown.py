"""The Payments tab draws a control; the server must not refuse it.

2026-12-01, the owner, on an old night in an act's Payments tab: *"i checked
payments tab, there is an old gig i wanted to mark as paid but got this popup
'GigsFill pays you for this gig, so its status comes from the payment
itself. This is only for gigs the venue pays directly.' ...This is wrong since
the gig says 'Venue Pays you' under the dropdown 'pending' or 'Mark as
Paid'."*

He was right, and both halves of the page were reading different sources for
one question:

  * the DROPDOWN appears when the artist's `transactions` row is
    `self_pay_fee` or `free_trial` -- the recorded fact that no platform money
    moved (`stripe_connect._attach_self_pay_status`);
  * the GATE on writing to it asked `billing_mode.mode_for_gig`, i.e. the
    venue's ARRANGEMENT as the history reads it now.

Those can only disagree one way, and it is the way that bit: a FREE TRIAL is
never appended to `venue_billing_mode_history` (`is_free_trial` reads the
current override row and nothing else), so the moment a trial ends, every
night played under it reads `full_service` for ever. Live gig 759 was exactly
that -- two `free_trial` rows, no override row left at all -- so the tab drew
Pending / Mark as Paid and then 409'd, with a sentence denying what the same
row had said two inches away. A refusal the UI contradicts is indistinguishable
from a dead button.

`billing_mode.recorded_payer` is the shared answer. The gate asks it first and
falls back to the arrangement only for a gig with nothing recorded; the same
line fixes the inverse, where a venue on a trial TODAY re-labelled every night
GigsFill really did pay.
"""
import datetime as dt
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import band_splits as bs
from backend.routes import stripe_connect as sc
from backend.services import billing_mode as bm
from tests.conftest import create_real_table

ROOT = pathlib.Path(__file__).resolve().parent.parent

OWNER = type("U", (), {"id": 820, "is_admin": "false", "email": "o@x.test"})()

ARTIST = 821
OTHER_ARTIST = 822
VENUE = 823
TRIAL_GIG = 824     # played while the venue was on a free trial
FS_GIG = 825        # a full-service night, GigsFill paid
FUTURE_GIG = 826    # not played yet


def _past(days=21):
    return (dt.datetime.utcnow() - dt.timedelta(days=days)).strftime("%Y-%m-%d")


def _future(days=21):
    return (dt.datetime.utcnow() + dt.timedelta(days=days)).strftime("%Y-%m-%d")


def _txn(db, gig_id, artist_id, ttype, status):
    db.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 820, 820, 20000, 21000, 19000, 2000, :t, :s)"""),
        {"g": gig_id, "a": artist_id, "t": ttype, "s": status})


@pytest.fixture
def world(db):
    create_real_table(db, "artist_gig_payment_status", "gig_band_splits",
                      "artist_band_members", constraints=True)
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(820, 'Tris', 'Q', 'o@x.test', 'x', 'false')"))
    for aid, name in ((ARTIST, "The Comped"), (OTHER_ARTIST, "The Charged")):
        db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (:a, 820, :n)"), {"a": aid, "n": name})
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "state) VALUES (:v, 820, 'The Comp Room', 'CA')"),
               {"v": VENUE})
    # Every gig carries real times, because `gig_end_utc` returns None without
    # them and "has this night happened" is the hinge of the whole fix.
    for gid, when in ((TRIAL_GIG, _past()), (FS_GIG, _past(20)),
                      (FUTURE_GIG, _future())):
        db.execute(text("""INSERT OR IGNORE INTO gigs
                (id, venue_id, date, start_time, end_time, status, pay,
                 artist_id)
                VALUES (:g, :v, :d, '19:00', '23:00', 'booked', 200, :a)"""),
                   {"g": gid, "v": VENUE, "d": when, "a": ARTIST})
    # The trial night, as production left it: the comped transaction rows and
    # NOTHING else. No override row (the trial is over), no history row (a
    # trial is never written to one).
    _txn(db, TRIAL_GIG, ARTIST, "free_trial", "free_trial")
    _txn(db, FS_GIG, ARTIST, "artist_payout", "paid")
    _txn(db, FUTURE_GIG, ARTIST, "artist_payout", "scheduled")
    db.commit()
    return db


# ── the reported bug ──────────────────────────────────────────────────────

def test_a_night_from_an_ended_free_trial_can_be_marked_paid(world):
    """The whole report. The venue paid this act in cash on the night; the
    act is keeping its own record of that, which is all this status is."""
    row = [t for t in sc.get_artist_transactions(
        artist_id=ARTIST, user=OWNER, db=world)
        if t["gig_id"] == TRIAL_GIG][0]
    assert row["self_paid"] is True, "the tab draws the dropdown"

    out = bs.set_payment_status(artist_id=ARTIST, gig_id=TRIAL_GIG,
                                data={"status": "paid"}, user=OWNER, db=world)
    assert out["status"] == "paid", "and the server accepts what it drew"
    assert bs.get_payment_statuses(
        artist_id=ARTIST, user=OWNER, db=world
    )["statuses"] == {str(TRIAL_GIG): "paid"}


def test_the_arrangement_alone_gets_that_night_wrong(world):
    """Why the gate could not go on asking `mode_at`. This is not a complaint
    about `mode_at` -- it is historical and correct on the axis it records.
    The trial is simply not on that axis."""
    end = bm.gig_end_utc(world, TRIAL_GIG)
    assert end and end <= dt.datetime.utcnow(), "the night has happened"
    assert bm.mode_at(world, VENUE, end) == bm.FULL_SERVICE, (
        "the history has never heard of the trial")
    assert bm.is_free_trial(world, VENUE) is False, "and it is over now"
    # The recorded row is the only surviving trace, and it is enough.
    assert bm.recorded_payer(world, TRIAL_GIG) == bm.FREE_TRIAL
    assert bm.mode_for_gig(world, TRIAL_GIG) == bm.FREE_TRIAL


def test_who_pays_the_artist_does_not_credit_gigsfill_for_a_comp(world):
    """The same root cause with a worse sentence: the gig modal's "Who pays
    the artist" line told the act *"GigsFill paid you the day after the
    gig"* about a night GigsFill comped, and told the venue its card had
    been charged for it. Both were false, and both sound authoritative."""
    d = bm.disclosure(world, TRIAL_GIG, VENUE, "The Comp Room")
    assert d["settled"] is True
    assert "GigsFill paid you" not in d["artist"]
    assert "The Comp Room" in d["artist"], d["artist"]
    assert "card was charged" not in d["venue"], d["venue"]


# ── the same line, inverted ───────────────────────────────────────────────

def test_a_trial_today_does_not_rewrite_a_night_gigsfill_paid(world):
    """`is_free_trial` is present tense, so a venue on a trial right now
    answered FREE_TRIAL for every gig it had ever had -- including one
    GigsFill paid out on, where an editable status is the contradiction the
    gate exists to prevent."""
    world.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended, billing_mode)
            VALUES (:v, 1, NULL)"""), {"v": VENUE})
    world.commit()
    assert bm.is_free_trial(world, VENUE) is True, "on a trial today"

    assert bm.mode_for_gig(world, FS_GIG) == bm.FULL_SERVICE, (
        "but that night was paid by GigsFill and still is")
    row = [t for t in sc.get_artist_transactions(
        artist_id=ARTIST, user=OWNER, db=world)
        if t["gig_id"] == FS_GIG][0]
    assert row["self_paid"] is False, "the tab draws no dropdown"
    with pytest.raises(HTTPException) as e:
        bs.set_payment_status(artist_id=ARTIST, gig_id=FS_GIG,
                              data={"status": "paid"}, user=OWNER, db=world)
    assert e.value.status_code == 409, "and the server refuses, agreeing"


def test_a_trial_today_still_governs_a_night_not_yet_played(world):
    """The new branch is scoped to a night that has HAPPENED. Before then the
    arrangement can still change and nothing has moved, which is the whole
    premise of `mode_for_gig` and of the day-of reminder."""
    world.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended, billing_mode)
            VALUES (:v, 1, NULL)"""), {"v": VENUE})
    world.commit()
    assert bm.mode_for_gig(world, FUTURE_GIG) == bm.FREE_TRIAL


# ── one question, asked the same way by both surfaces ─────────────────────

def test_the_gate_and_the_dropdown_agree_on_every_recorded_type(world):
    """The invariant, rather than the four instances of it. For each type the
    Payments tab lists, the dropdown's presence and the gate's answer are the
    same fact -- which is what it means for there to be one list."""
    listed = (bm.TXN_TYPES_GIGSFILL_PAID + bm.TXN_TYPES_SELF_PAID)
    assert set(listed) == {"artist_payout", "single", "free_trial",
                           "self_pay_fee"}, (
        "the Earnings History query's own type list; if it grows, both sides "
        "of this invariant have to learn the new value together")
    for i, ttype in enumerate(listed):
        gid = 8400 + i
        world.execute(text("""INSERT INTO gigs
                (id, venue_id, date, start_time, end_time, status, pay,
                 artist_id)
                VALUES (:g, :v, :d, '19:00', '23:00', 'booked', 200, :a)"""),
                      {"g": gid, "v": VENUE, "d": _past(15), "a": ARTIST})
        _txn(world, gid, ARTIST, ttype, "paid")
        world.commit()
        row = [t for t in sc.get_artist_transactions(
            artist_id=ARTIST, user=OWNER, db=world) if t["gig_id"] == gid][0]
        drawn = bool(row["self_paid"])
        refused = bs.gigsfill_is_paying(world, gid, ARTIST)
        assert drawn is not refused, (
            f"{ttype}: the tab draws the dropdown={drawn} and the gate "
            f"refuses={refused} -- one of them is lying to the act")


def test_neither_surface_keeps_a_private_copy_of_the_rule(world):
    """Two hand-copied lists is how these drifted apart in the first place,
    and it is the same correction `email_html_safe.py` made for the four
    renderers.

    This asserted the specific name `TXN_TYPES_SELF_PAID` until
    2026-12-01, when the shared thing stopped being a LIST and became a
    predicate: `row_is_self_paid(type, status)`, because a type alone
    cannot say whether money moved for a row -- `convert_to_self_pay`
    retypes only the parent and suspends the children. Pinning the symbol
    rather than the rule made this fail on an improvement, so it now
    asserts what it always meant: the Payments tab reads the rule from
    `billing_mode` and spells out none of it itself.
    """
    src = pathlib.Path(ROOT, "backend/routes/stripe_connect.py").read_text()
    fn = src[src.index("def _attach_self_pay_status"):]
    fn = fn[:fn.index("\ndef ")]
    assert "row_is_self_paid" in fn, (
        "the Payments tab no longer asks the shared predicate")
    body = fn[fn.index('"""', fn.index('"""') + 3) + 3:]   # past the docstring
    for literal in ("self_pay_fee", "artist_payout", "suspended"):
        assert f'"{literal}"' not in body and f"'{literal}'" not in body, (
            f"the Payments tab spells out {literal!r} instead of asking "
            f"`row_is_self_paid`")
    gate = src = pathlib.Path(ROOT, "backend/routes/band_splits.py").read_text()
    gate = gate[gate.index("def gigsfill_is_paying"):]
    assert "recorded_payer" in gate, (
        "the gate has stopped asking what was recorded")


# ── scope, and failing closed ─────────────────────────────────────────────

def test_the_answer_is_per_act_on_a_shared_night(world):
    """One night can carry one row per act and they need not agree: a venue
    may be comped for a headliner it booked through a promoter and charged
    for the opener. The gate is the act's own ledger, so it asks about the
    act's own row."""
    world.execute(text("""INSERT INTO gig_slots
            (gig_id, slot_number, artist_id, status, start_time, end_time)
            VALUES (:g, 2, :a, 'booked', '21:00', '23:00')"""),
                  {"g": TRIAL_GIG, "a": OTHER_ARTIST})
    _txn(world, TRIAL_GIG, OTHER_ARTIST, "artist_payout", "paid")
    world.commit()
    assert bs.gigsfill_is_paying(world, TRIAL_GIG, ARTIST) is False
    assert bs.gigsfill_is_paying(world, TRIAL_GIG, OTHER_ARTIST) is True
    # Unscoped, it must fail CLOSED rather than pick one.
    assert bs.gigsfill_is_paying(world, TRIAL_GIG) is True


def test_it_still_fails_closed_when_it_cannot_read_anything(world):
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("database gone")
    assert bs.gigsfill_is_paying(_Broken(), TRIAL_GIG) is True
    assert bs.gigsfill_is_paying(_Broken(), TRIAL_GIG, ARTIST) is True


def test_nothing_recorded_leaves_the_arrangement_in_charge(world):
    """A gig with no transaction row has had nothing recorded about it, so
    there is no fact to prefer and the arrangement is the only answer."""
    world.execute(text("DELETE FROM transactions WHERE gig_id = :g"),
                  {"g": TRIAL_GIG})
    world.commit()
    assert bm.recorded_payer(world, TRIAL_GIG) is None
    assert bm.mode_for_gig(world, TRIAL_GIG) == bm.FULL_SERVICE
    assert bs.gigsfill_is_paying(world, TRIAL_GIG, ARTIST) is True
