"""Clearing a dead recommendation off your own list, without moving credit.

2026-12-01, the owner, on the profile's Recommend tab: *"we need a delete
button so users can remove dead weight"*.

The reason this is not a one-line DELETE is that those rows are attribution
evidence, not a list. Two things depend on a row EXISTING:

  * another sender's row reads **"Claimed by other"** because of
    `prior_sender_count` -- the count of earlier sends to the same address by
    anybody else. Hard-delete the first sender's row and the second sender's
    claim is silently promoted, in the direction nobody would ever notice;
  * a **converted** row is the live link between a venue signup and this
    affiliate's credit, derived by joining the recipient's email to
    `affiliate_referrals`. It is the opposite of dead weight.

So the delete is SOFT -- off the sender's list, still counted by everything
that reasons about who got there first -- and refused outright on a converted
row. Sent, Opened link, Bounced and Claimed by other are all fair game.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import affiliate as aff
from tests.conftest import create_real_table

A = type("U", (), {"id": 701, "is_admin": "false", "email": "a@x.test"})()
B = type("U", (), {"id": 702, "is_admin": "false", "email": "b@x.test"})()


@pytest.fixture
def world(db):
    # `constraints=True` for the real PRIMARY KEY: these rows are addressed
    # by id, and `create_real_table` otherwise drops the key and leaves every
    # id NULL -- so `WHERE id = :eid` matches nothing and every delete 404s,
    # which looks exactly like the endpoint being broken.
    create_real_table(db, "affiliate_recommend_emails", "affiliate_referrals",
                      constraints=True)
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (701, 'Ann', 'First', 'a@x.test', 'h'),
               (702, 'Bob', 'Second', 'b@x.test', 'h'),
               (703, 'Val', 'Enue', 'room@venue.test', 'h')"""))
    db.commit()
    return db


def _row(db, sender, email, sent_at, name=None, clicked=0, bounce=None):
    db.execute(text("""
        INSERT INTO affiliate_recommend_emails
            (sender_user_id, recipient_email, recipient_name, affiliate_code,
             sent_at, clicked, bounce_reason, attributable)
        VALUES (:s, :e, :n, 'AFF-X', :at, :c, :b, 1)"""),
        {"s": sender, "e": email, "n": name, "at": sent_at, "c": clicked,
         "b": bounce})
    db.commit()
    return db.execute(text(
        "SELECT id FROM affiliate_recommend_emails "
        " WHERE sender_user_id = :s AND recipient_email = :e "
        " ORDER BY id DESC LIMIT 1"), {"s": sender, "e": email}).scalar()


def _statuses(db, user):
    return {r["recipient_email"]: r["status"]
            for r in aff.get_my_recommend_emails(user=user, db=db)}


# ── it comes off the list ─────────────────────────────────────────────────

def test_a_dead_row_leaves_the_senders_list(world):
    rid = _row(world, 701, "cold@room.test", "2026-11-01 10:00:00", name="Cold")
    assert "cold@room.test" in _statuses(world, A)
    out = aff.delete_recommend_email(email_id=rid, user=A, db=world)
    assert out == {"ok": True}
    assert "cold@room.test" not in _statuses(world, A)


def test_the_row_is_still_there_it_is_just_hidden(world):
    """Soft, so everything that reasons about who reached an address first
    still sees it."""
    rid = _row(world, 701, "cold@room.test", "2026-11-01 10:00:00")
    aff.delete_recommend_email(email_id=rid, user=A, db=world)
    row = world.execute(text(
        "SELECT deleted_at FROM affiliate_recommend_emails WHERE id = :i"),
        {"i": rid}).mappings().first()
    assert row is not None, "the row was hard-deleted"
    assert row["deleted_at"] is not None


# ── and it does not hand anyone else a claim ──────────────────────────────

def test_tidying_your_list_does_not_promote_someone_elses_claim(world):
    """The whole reason this is soft.

    Ann reached the address first, so Bob's row reads "Claimed by other".
    If Ann clearing her list flipped Bob's row to a live claim, an affiliate
    could hand away credit by housekeeping -- and neither of them would see
    it happen.
    """
    ann = _row(world, 701, "room@venue.test", "2026-11-01 10:00:00")
    _row(world, 702, "room@venue.test", "2026-11-05 10:00:00")
    assert _statuses(world, B)["room@venue.test"] == "claimed_by_other"

    aff.delete_recommend_email(email_id=ann, user=A, db=world)

    assert _statuses(world, B)["room@venue.test"] == "claimed_by_other", (
        "Ann tidying her own list promoted Bob's claim to an address she "
        "reached first")


# ── a converted row is not dead weight ────────────────────────────────────

def _make_converted(db, sender, email):
    rid = _row(db, sender, email, "2026-11-01 10:00:00")
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name)
                       VALUES (7701, 703, 'The Room')"""))
    db.execute(text("""INSERT INTO affiliate_referrals
                        (affiliate_user_id, venue_id, link_method)
                       VALUES (:s, 7701, 'recommend')"""), {"s": sender})
    db.commit()
    return rid


def test_a_converted_row_is_refused(world):
    rid = _make_converted(world, 701, "room@venue.test")
    assert _statuses(world, A)["room@venue.test"] == "converted"
    with pytest.raises(HTTPException) as e:
        aff.delete_recommend_email(email_id=rid, user=A, db=world)
    assert e.value.status_code == 409
    assert "converted" in str(e.value.detail).lower()
    assert _statuses(world, A)["room@venue.test"] == "converted", (
        "it was removed anyway")


def test_a_signup_with_no_link_to_you_can_still_be_cleared(world):
    """The recipient became a venue but is not credited to this affiliate --
    no credit to lose, so it is the sender's to tidy."""
    rid = _row(world, 701, "room@venue.test", "2026-11-01 10:00:00")
    world.execute(text("""INSERT INTO venues (id, user_id, venue_name)
                          VALUES (7702, 703, 'The Room')"""))
    world.commit()
    assert _statuses(world, A)["room@venue.test"] == "signed_up_no_link"
    aff.delete_recommend_email(email_id=rid, user=A, db=world)
    assert "room@venue.test" not in _statuses(world, A)


def test_a_bounced_row_is_the_deadest_weight_of_all(world):
    rid = _row(world, 701, "gone@nowhere.test", "2026-11-01 10:00:00",
               bounce="550 no such user")
    assert _statuses(world, A)["gone@nowhere.test"] == "bounced"
    aff.delete_recommend_email(email_id=rid, user=A, db=world)
    assert "gone@nowhere.test" not in _statuses(world, A)


# ── scope ─────────────────────────────────────────────────────────────────

def test_you_cannot_remove_somebody_elses_row(world):
    rid = _row(world, 702, "cold@room.test", "2026-11-01 10:00:00")
    with pytest.raises(HTTPException) as e:
        aff.delete_recommend_email(email_id=rid, user=A, db=world)
    assert e.value.status_code == 404
    assert "cold@room.test" in _statuses(world, B), "Bob's row went anyway"


def test_removing_the_same_row_twice_is_a_404_not_a_second_delete(world):
    rid = _row(world, 701, "cold@room.test", "2026-11-01 10:00:00")
    aff.delete_recommend_email(email_id=rid, user=A, db=world)
    with pytest.raises(HTTPException) as e:
        aff.delete_recommend_email(email_id=rid, user=A, db=world)
    assert e.value.status_code == 404


def test_an_unknown_id_is_a_404(world):
    with pytest.raises(HTTPException) as e:
        aff.delete_recommend_email(email_id=99999, user=A, db=world)
    assert e.value.status_code == 404


# ── the button the page draws ─────────────────────────────────────────────

def test_the_page_draws_no_delete_button_on_a_converted_row():
    """The server refuses it, and a control the server refuses is the
    dead-button shape this repo keeps finding."""
    import pathlib
    js = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/user-affiliate.js").read_text()
    i = js.index("deleteAffRecommend(${e.id}")
    window = js[max(0, i - 400):i]
    assert "e.status === 'converted' ? '' :" in window, (
        "the Delete button is drawn on every row, including the one the "
        "server refuses")


def test_the_confirm_says_what_the_removal_does_not_do():
    """"Delete" reads as "erase the record", and this one deliberately keeps
    the half that decides who reached the address first. Saying so is the
    difference between a tidy-up and a user thinking they destroyed
    evidence."""
    import pathlib
    js = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/user-affiliate.js").read_text()
    fn = js[js.index("async function deleteAffRecommend"):]
    fn = fn[:fn.index("window.deleteAffRecommend")]
    assert "showConfirm" in fn, "it removes the row with no confirmation"
    assert "reached that address first" in fn, (
        "the confirm does not say the attribution is kept")
    assert "recommend them again later" in fn
