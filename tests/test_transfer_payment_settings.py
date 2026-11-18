"""Handing an act or a venue over: keep the payment settings, or clear them.

2026-11-17, the owner: *"transferring, it's fine to keep payment settings.
maybe we can add that as an option when transferring, the popup that comes up,
give them option to clear payment settings are leave as is...default to leave
as is?"*

So: opt-in, off by default, and refused outright while money is still moving —
the sweeps read these columns when they run, so clearing one mid-flight
strands a payout or fails a charge. The transfer itself is never blocked by
the option; untick it and it goes through.
"""
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import entity_users as eu

ROOT = pathlib.Path(__file__).resolve().parent.parent

OLD = type("U", (), {"id": 870, "is_admin": "false", "email": "old@x.test"})()
NEW = type("U", (), {"id": 871, "is_admin": "false", "email": "new@x.test"})()

ACCT = "acct_handedOver"
CARD = "pm_handedOver"


@pytest.fixture
def seeded(db):
    for uid, email in ((870, "old@x.test"), (871, "new@x.test")):
        db.execute(text("INSERT OR IGNORE INTO users (id, first_name, "
                        "last_name, email, password_hash, is_admin) VALUES "
                        "(:u, 'U', 'Ser', :e, 'x', 'false')"),
                   {"u": uid, "e": email})
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (301, 870, 'The Handover')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (302, 870, 'The Other Bar')"))
    for et, eid in (('artist', 301), ('venue', 302)):
        db.execute(text("""INSERT OR IGNORE INTO entity_users
                (entity_type, entity_id, user_id, role, added_by_user_id)
                VALUES (:et, :ei, 870, 'owner', 870)"""),
                   {"et": et, "ei": eid})
        db.execute(text("""INSERT OR IGNORE INTO entity_users
                (entity_type, entity_id, user_id, role, added_by_user_id)
                VALUES (:et, :ei, 871, 'member', 870)"""),
                   {"et": et, "ei": eid})
    db.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', 301, :a, 1)"""), {"a": ACCT})
    db.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_customer_id,
             stripe_payment_method_id)
            VALUES ('venue', 302, 'cus_x', :c)"""), {"c": CARD})
    db.commit()
    return db


def _acct(db):
    return db.execute(text(
        """SELECT stripe_connect_account_id FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=301""")).scalar()


def _card(db):
    return db.execute(text(
        """SELECT stripe_payment_method_id FROM entity_payment_settings
            WHERE entity_type='venue' AND entity_id=302""")).scalar()


def _owner(db, entity_type='artist'):
    tbl, eid = ('artists', 301) if entity_type == 'artist' else ('venues', 302)
    return db.execute(text(f"SELECT user_id FROM {tbl} WHERE id = :i"),
                      {"i": eid}).scalar()


def _owed_payout(db, status="scheduled"):
    db.execute(text("INSERT OR IGNORE INTO gigs (id, venue_id, date) "
                    "VALUES (9200, 302, '2026-11-01')"))
    db.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (9200, 301, 871, 870, 20000, 20000, 19000, 1000,
                    'artist_payout', :s)"""), {"s": status})
    db.commit()


def _owed_charge(db, status="scheduled"):
    db.execute(text("INSERT OR IGNORE INTO gigs (id, venue_id, date) "
                    "VALUES (9201, 302, '2026-11-01')"))
    db.execute(text("""INSERT INTO transactions
            (gig_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (9201, 870, 871, 20000, 20000, 19000, 1000,
                    'venue_charge', :s)"""), {"s": status})
    db.commit()


# ── the default ───────────────────────────────────────────────────────────

def test_the_default_is_to_leave_the_payment_settings_alone(seeded):
    """The owner's own answer: *"transferring, it's fine to keep payment
    settings... default to leave as is"*. Right for most hand-overs, because
    the settings describe the act, not the person."""
    out = eu._transfer_owner_self('artist', 301, {"new_owner_user_id": 871},
                                  OLD, seeded)
    assert out["ok"] is True
    assert out["payment_settings_cleared"] is False
    assert _acct(seeded) == ACCT
    assert _owner(seeded) == 871, "ownership still moved"


def test_an_absent_flag_is_the_same_as_off(seeded):
    eu._transfer_owner_self('venue', 302, {"new_owner_user_id": 871},
                            OLD, seeded)
    assert _card(seeded) == CARD


# ── clearing, when asked ──────────────────────────────────────────────────

def test_clearing_an_acts_payout_account(seeded):
    out = eu._transfer_owner_self('artist', 301,
                                  {"new_owner_user_id": 871,
                                   "clear_payment_settings": True},
                                  OLD, seeded)
    assert out["payment_settings_cleared"] is True
    assert "payout account was cleared" in out["message"]
    assert _acct(seeded) is None
    assert seeded.execute(text(
        """SELECT COALESCE(stripe_connect_onboarding_complete, 0)
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=301""")).scalar() == 0, (
        "the flag the booking gate and the payout sweep read must come down "
        "with the account")
    assert _owner(seeded) == 871


def test_the_cleared_account_is_recorded_not_forgotten(seeded):
    """The `acct_...` still exists on Stripe and may still hold a balance."""
    eu._transfer_owner_self('artist', 301,
                            {"new_owner_user_id": 871,
                             "clear_payment_settings": True}, OLD, seeded)
    assert seeded.execute(text(
        """SELECT previous_stripe_connect_account_id
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=301""")).scalar() == ACCT


def test_clearing_a_venues_card(seeded):
    out = eu._transfer_owner_self('venue', 302,
                                  {"new_owner_user_id": 871,
                                   "clear_payment_settings": True},
                                  OLD, seeded)
    assert out["payment_settings_cleared"] is True
    assert _card(seeded) is None
    assert seeded.execute(text(
        """SELECT stripe_customer_id FROM entity_payment_settings
            WHERE entity_type='venue' AND entity_id=302""")).scalar() == 'cus_x', (
        "the customer belongs to the venue; only the card is removed")


def test_a_venue_with_no_card_is_taken_off_public_search(seeded):
    """`payment_status = 'suspended'` is not cosmetic -- it is what hides a
    venue with no usable card from gig search. The reason string is one of
    NO_CARD_SUSPENSION_REASONS so the suspension can be lifted again."""
    eu._transfer_owner_self('venue', 302,
                            {"new_owner_user_id": 871,
                             "clear_payment_settings": True}, OLD, seeded)
    row = seeded.execute(text(
        """SELECT payment_status, payment_suspension_reason
             FROM venues WHERE id = 302""")).mappings().first()
    assert row["payment_status"] == 'suspended'
    from backend.services.billing_mode import NO_CARD_SUSPENSION_REASONS
    assert row["payment_suspension_reason"] in NO_CARD_SUSPENSION_REASONS


def test_a_free_trial_venue_is_not_hidden_by_the_clear(seeded):
    """Nothing is owed of a venue on a free trial, so removing a card it was
    never required to have must not take it off the map."""
    # A free trial is the ABSENCE of billing: `payments_suspended` with
    # `billing_mode` NULL, in venue_payment_overrides (see
    # services/billing_mode.is_free_trial).
    seeded.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended) VALUES (302, 1)"""))
    seeded.commit()
    eu._transfer_owner_self('venue', 302,
                            {"new_owner_user_id": 871,
                             "clear_payment_settings": True}, OLD, seeded)
    assert seeded.execute(text(
        "SELECT COALESCE(payment_status, 'active') FROM venues WHERE id = 302"
    )).scalar() != 'suspended'


# ── money still moving ────────────────────────────────────────────────────

def test_an_owed_payout_refuses_the_clear_and_the_whole_transfer(seeded):
    """The refusal has to come before anything is written, or the act is
    handed over with its payout account half-cleared."""
    _owed_payout(seeded)
    with pytest.raises(HTTPException) as e:
        eu._transfer_owner_self('artist', 301,
                                {"new_owner_user_id": 871,
                                 "clear_payment_settings": True}, OLD, seeded)
    assert e.value.status_code == 409
    assert "payout that hasn't gone out yet" in str(e.value.detail)
    assert _acct(seeded) == ACCT
    assert _owner(seeded) == 870, "the transfer did not happen either"


def test_the_transfer_still_goes_through_without_the_box(seeded):
    """The option is refused, never the hand-over itself."""
    _owed_payout(seeded)
    out = eu._transfer_owner_self('artist', 301, {"new_owner_user_id": 871},
                                  OLD, seeded)
    assert out["ok"] is True and _owner(seeded) == 871
    assert _acct(seeded) == ACCT


def test_a_payout_already_sent_does_not_stand_in_the_way(seeded):
    _owed_payout(seeded, status="transferred")
    eu._transfer_owner_self('artist', 301,
                            {"new_owner_user_id": 871,
                             "clear_payment_settings": True}, OLD, seeded)
    assert _acct(seeded) is None


def test_an_uncharged_venue_charge_refuses_the_card_removal(seeded):
    """The charge sweep reads the card when it runs: remove it now and a gig
    that was played never gets paid for."""
    _owed_charge(seeded)
    with pytest.raises(HTTPException) as e:
        eu._transfer_owner_self('venue', 302,
                                {"new_owner_user_id": 871,
                                 "clear_payment_settings": True}, OLD, seeded)
    assert e.value.status_code == 409
    assert "charge that hasn't been taken yet" in str(e.value.detail)
    assert _card(seeded) == CARD
    assert _owner(seeded, 'venue') == 870


def test_a_charge_already_taken_does_not_stand_in_the_way(seeded):
    _owed_charge(seeded, status="paid")
    eu._transfer_owner_self('venue', 302,
                            {"new_owner_user_id": 871,
                             "clear_payment_settings": True}, OLD, seeded)
    assert _card(seeded) is None


# ── who may do it ─────────────────────────────────────────────────────────

def test_only_the_current_owner_can_transfer(seeded):
    with pytest.raises(HTTPException) as e:
        eu._transfer_owner_self('artist', 301,
                                {"new_owner_user_id": 870,
                                 "clear_payment_settings": True}, NEW, seeded)
    assert e.value.status_code == 403
    assert _acct(seeded) == ACCT, "and the clear did not run either"


# ── the dialog ────────────────────────────────────────────────────────────

def test_the_box_is_in_the_dialog_and_starts_unticked():
    js = pathlib.Path(ROOT, "app/static/js/entity-users.js").read_text()
    body = js[js.index("openTransferOwnerModal()"):]
    body = body[:body.index("async transferOwner")]
    assert '_transferClearPayment' in body
    box = body[body.index('id="_transferClearPayment"'):][:200]
    assert "checked" not in box, "default is to leave the settings as they are"
    # Both sides are described in their own words.
    assert "payout account" in body and "payment card" in body


def test_the_dialogs_answer_is_what_gets_sent():
    js = pathlib.Path(ROOT, "app/static/js/entity-users.js").read_text()
    send = js[js.index("async transferOwner"):]
    send = send[:send.index("async revokeInvitation")]
    assert "clear_payment_settings: !!clearPaymentSettings" in send
    caller = js[js.index("openTransferOwnerModal()"):]
    caller = caller[:caller.index("async transferOwner")]
    assert "this.transferOwner(newOwnerId, !!(box && box.checked))" in caller


def test_clearing_a_card_never_weakens_an_existing_suspension(seeded):
    """2026-11-18 audit. A venue can already be suspended for something
    STRONGER than having no card: "Payment failed: ..." from the charge
    sweep, or "Self-pay platform fees unpaid: ..." from the monthly billing.
    Neither is in `NO_CARD_SUSPENSION_REASONS`, so neither can be lifted by
    `clear_no_card_suspension` -- but writing 'Payment card removed' over one
    of them hands it a reason that CAN be lifted, and a venue that owes money
    comes back to life the next time a trial starts."""
    from backend.services.billing_mode import NO_CARD_SUSPENSION_REASONS
    for stronger in ("Payment failed: card_declined",
                     "Self-pay platform fees unpaid: insufficient_funds"):
        seeded.execute(text("""UPDATE venues
                                 SET payment_status = 'suspended',
                                     payment_suspension_reason = :why
                               WHERE id = 302"""), {"why": stronger})
        seeded.execute(text("""UPDATE entity_payment_settings
                                 SET stripe_payment_method_id = :c
                               WHERE entity_type='venue' AND entity_id=302"""),
                       {"c": CARD})
        seeded.execute(text("UPDATE venues SET user_id = 870 WHERE id = 302"))
        seeded.commit()

        eu._transfer_owner_self('venue', 302,
                                {"new_owner_user_id": 871,
                                 "clear_payment_settings": True}, OLD, seeded)
        row = seeded.execute(text(
            """SELECT payment_status, payment_suspension_reason
                 FROM venues WHERE id = 302""")).mappings().first()
        assert row["payment_status"] == 'suspended'
        assert row["payment_suspension_reason"] == stronger, (
            f"{stronger!r} was overwritten")
        assert row["payment_suspension_reason"] not in NO_CARD_SUSPENSION_REASONS
        assert _card(seeded) is None, "and the card still went"


def test_an_unsuspended_venue_is_still_suspended_by_the_clear(seeded):
    """The guard must not stop the suspension that SHOULD happen."""
    eu._transfer_owner_self('venue', 302,
                            {"new_owner_user_id": 871,
                             "clear_payment_settings": True}, OLD, seeded)
    row = seeded.execute(text(
        """SELECT payment_status, payment_suspension_reason
             FROM venues WHERE id = 302""")).mappings().first()
    assert row["payment_status"] == 'suspended'
    assert row["payment_suspension_reason"] == 'Payment card removed'
