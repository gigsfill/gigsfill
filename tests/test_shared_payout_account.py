"""One payout account, several bands.

2026-11-17, the owner: *"user has multiple artists, when setting up band 2,
let's give them the option to use the payment info from payment band 1 that
they can use."*

Legitimate with Stripe, and the reason matters: a connected account is the
**recipient** of the money, not the seller. One person playing in two bands
is one recipient — same legal name, same SSN, same bank — so a second round
of the same details collects nothing new, costs another monthly per-account
fee, and asks again for the thing artists actually balk at.

The guardrails are the design, because this decides where money lands.
"""
import os
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import stripe_connect as sc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

OWNER = type("U", (), {"id": 850, "is_admin": "false",
                       "email": "two-bands@example.com"})()
OTHER = type("U", (), {"id": 851, "is_admin": "false",
                       "email": "other-owner@example.com"})()
COMANAGER = type("U", (), {"id": 852, "is_admin": "false",
                           "email": "comanager@example.com"})()

ACCT = "acct_sharedOne"


@pytest.fixture
def seeded(db):
    for uid, email in ((850, "two-bands@example.com"),
                       (851, "other-owner@example.com"),
                       (852, "comanager@example.com")):
        db.execute(text("INSERT OR IGNORE INTO users (id, first_name, "
                        "last_name, email, password_hash, is_admin) VALUES "
                        "(:u, 'U', 'Ser', :e, 'x', 'false')"),
                   {"u": uid, "e": email})
    # Two acts, same owner: band 1 is set up, band 2 is not.
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (101, 850, 'Band One')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (102, 850, 'Band Two')"))
    # A third act belonging to somebody else.
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (103, 851, 'Not Theirs')"))
    db.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', 101, :a, 1)"""), {"a": ACCT})
    db.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', 103, 'acct_somebodyElse', 1)"""))
    db.commit()
    return db


def _acct(db, artist_id):
    return db.execute(
        text("""SELECT stripe_connect_account_id FROM entity_payment_settings
                 WHERE entity_type='artist' AND entity_id = :a"""),
        {"a": artist_id}).scalar()


# ── what is on offer ──────────────────────────────────────────────────────

def test_band_two_is_offered_band_ones_account(seeded):
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["can_reuse"] is True
    assert [o["artist_name"] for o in out["options"]] == ["Band One"]
    assert out["options"][0]["artist_id"] == 101


def test_the_account_id_is_never_sent_to_the_browser(seeded):
    """An `acct_...` on screen is a credential-shaped string of no use to
    the person picking; the name is what they choose by."""
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert ACCT not in str(out)


def test_an_act_that_already_has_one_is_offered_nothing(seeded):
    """Re-pointing an existing account could strand a payout that has not
    landed, so it must not be on offer at all.

    A third act WITH a finished account exists here on purpose: without one
    there is nothing to offer anyway, and the test would pass whether or not
    the has-its-own check was doing anything."""
    seeded.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (106, 850, 'Band Five')"))
    seeded.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', 106, 'acct_bandFive', 1)"""))
    seeded.commit()
    out = sc.reusable_payout_accounts(artist_id=101, user=OWNER, db=seeded)
    assert [o["artist_name"] for o in out["options"]] == ["Band Five"], (
        "there IS something it could technically point at")
    assert out["has_own_account"] is True
    assert out["can_reuse"] is False, (
        "but it has its own, so nothing is offered")


def test_somebody_elses_act_is_never_on_the_list(seeded):
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert all(o["artist_id"] != 103 for o in out["options"]), out["options"]


def test_an_unfinished_account_is_not_offered(seeded):
    """Copying a half-onboarded account just moves the unfinished state, and
    the completion flag is what the booking gate and the payout sweep read."""
    seeded.execute(text("""UPDATE entity_payment_settings
                             SET stripe_connect_onboarding_complete = 0
                           WHERE entity_id = 101 AND entity_type='artist'"""))
    seeded.commit()
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["options"] == [] and out["can_reuse"] is False


def test_the_only_act_a_user_has_sees_nothing(seeded):
    """The common case: the block stays hidden rather than offering an empty
    dropdown."""
    seeded.execute(text("DELETE FROM artists WHERE id = 101"))
    seeded.commit()
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["can_reuse"] is False and out["options"] == []


# ── linking it ────────────────────────────────────────────────────────────

def test_linking_points_band_two_at_the_same_account(seeded):
    out = sc.reuse_payout_account(artist_id=102,
                                  data={"source_artist_id": 101},
                                  user=OWNER, db=seeded)
    assert out["ok"] is True
    assert out["shared_with"] == "Band One"
    assert _acct(seeded, 102) == ACCT
    assert seeded.execute(text(
        """SELECT stripe_connect_onboarding_complete FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=102""")).scalar() == 1


def test_the_booking_gate_is_satisfied_by_the_shared_account(seeded):
    """The point of the whole feature: this is the flag the booking gate and
    the payout sweep read, so band two can be booked without a second round
    of bank details."""
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    ok = seeded.execute(text(
        """SELECT COALESCE(stripe_connect_onboarding_complete, 0)
             FROM entity_payment_settings
            WHERE entity_type = 'artist' AND entity_id = 102""")).scalar()
    assert int(ok or 0) == 1


def test_linking_works_when_a_settings_row_already_exists(seeded):
    """The UPDATE branch. An act that has a payment-settings row with no
    account yet -- which is what a venue-W-9 flow or a part-finished attempt
    leaves behind -- must come out of this able to be paid, same as the
    INSERT branch."""
    seeded.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, default_payment_method)
            VALUES ('artist', 102, 'stripe')"""))
    seeded.commit()
    out = sc.reuse_payout_account(artist_id=102,
                                  data={"source_artist_id": 101},
                                  user=OWNER, db=seeded)
    assert out["ok"] is True
    row = seeded.execute(text(
        """SELECT stripe_connect_account_id AS acct,
                  COALESCE(stripe_connect_onboarding_complete, 0) AS done
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=102""")).mappings().first()
    assert row["acct"] == ACCT
    assert int(row["done"]) == 1, (
        "the flag is what the booking gate and the payout sweep read")
    # And exactly one row, not a second one alongside it.
    assert seeded.execute(text(
        """SELECT COUNT(*) FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=102""")).scalar() == 1


def test_linking_twice_is_harmless(seeded):
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    out = sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                                  user=OWNER, db=seeded)
    assert out["already"] is True


def test_a_comanager_cannot_redirect_money_between_two_owners_acts(seeded):
    """THE guardrail. `check_artist_access` passes for a co-manager, so
    access to both is not enough: a co-manager of two acts owned by two
    different people must not be able to point one act's payouts at the
    other person's account."""
    for aid in (102, 103):
        seeded.execute(text("""INSERT INTO entity_users
                (entity_type, entity_id, user_id, role, added_by_user_id)
                VALUES ('artist', :a, 852, 'manager', 850)"""), {"a": aid})
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102,
                                data={"source_artist_id": 103},
                                user=COMANAGER, db=seeded)
    assert e.value.status_code == 403
    assert "same account" in str(e.value.detail)
    assert _acct(seeded, 102) is None, "nothing was written"


def test_an_account_already_in_place_is_not_overwritten(seeded):
    """It may be holding a payout that has not landed."""
    seeded.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', 102, 'acct_bandTwoOwn', 1)"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 409
    assert _acct(seeded, 102) == "acct_bandTwoOwn"


def test_an_unfinished_source_is_refused_with_the_reason(seeded):
    seeded.execute(text("""UPDATE entity_payment_settings
                             SET stripe_connect_onboarding_complete = 0
                           WHERE entity_id = 101 AND entity_type='artist'"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 400
    assert "isn't finished" in str(e.value.detail)


def test_a_source_with_no_account_is_refused(seeded):
    seeded.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (104, 850, 'Band Three')"))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 104},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 400


def test_linking_an_act_to_itself_is_refused(seeded):
    """Pinned by its message: without that, removing the `== artist_id` test
    still raised 400 from the next check along, and the test passed."""
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 102},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 400
    assert "Pick which band" in str(e.value.detail)
    with pytest.raises(HTTPException):
        sc.reuse_payout_account(artist_id=102, data={}, user=OWNER, db=seeded)


# ── unlinking ─────────────────────────────────────────────────────────────

def test_a_shared_account_can_be_unlinked(seeded):
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    sc.unlink_payout_account(artist_id=102, user=OWNER, db=seeded)
    assert _acct(seeded, 102) is None
    assert _acct(seeded, 101) == ACCT, "band one keeps its own account"


def test_an_acts_only_account_cannot_be_unlinked(seeded):
    """Forgetting an `acct_...` that nothing else references would orphan a
    Stripe account that still exists, still costs, and may still hold
    money."""
    with pytest.raises(HTTPException) as e:
        sc.unlink_payout_account(artist_id=101, user=OWNER, db=seeded)
    assert e.value.status_code == 409
    assert _acct(seeded, 101) == ACCT


def test_the_offer_says_when_an_account_is_already_shared(seeded):
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    seeded.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (105, 850, 'Band Four')"))
    seeded.commit()
    out = sc.reusable_payout_accounts(artist_id=105, user=OWNER, db=seeded)
    counts = {o["artist_name"]: o["shared_with_count"] for o in out["options"]}
    assert counts["Band One"] == 2 and counts["Band Two"] == 2, counts


# ── the UI ────────────────────────────────────────────────────────────────

def test_the_dropdown_is_hidden_until_there_is_something_to_offer():
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function loadReusablePayoutAccounts"):]
    fn = fn[:fn.index("\n}")]
    assert "!data.can_reuse" in fn and "wrap.style.display = 'none'" in fn
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    assert 'id="artistReuseAccount" style="display:none' in page


def test_the_button_always_comes_back():
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function artistReusePayoutAccount"):]
    assert "btn.textContent = label;" in fn and "btn.disabled = false;" in fn


def test_the_panel_says_both_acts_share_the_one_account():
    """Nobody should be surprised later about where the money lands."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    block = page[page.index('id="artistReuseAccount"'):]
    block = block[:block.index("</div>\n      </div>")]
    assert "payouts land in that one account" in block
