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
import datetime as _dt
import os
import pathlib
import re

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
                        "last_name, email, password, is_admin) VALUES "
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


def test_a_comanager_cannot_touch_the_payout_account_at_all(seeded):
    """2026-11-17, the owner: *"wondering if only Managing member can change
    the Payment settings instead?"* -- yes. A payout account is the owner's
    legal name, SSN and bank; a co-manager invited to help run the calendar
    has no business pointing the band's money anywhere."""
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 102, 852, 'manager', 850)"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                                user=COMANAGER, db=seeded)
    assert e.value.status_code == 403
    assert "account owner" in str(e.value.detail)
    assert _acct(seeded, 102) is None, "nothing was written"


def test_the_page_tells_a_comanager_rather_than_offering_a_button(seeded):
    """The read is still open to them -- it says nothing about a bank -- but
    `can_manage` is false, so the page explains instead of handing over a
    button that 403s."""
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 102, 852, 'manager', 850)"""))
    seeded.commit()
    out = sc.reusable_payout_accounts(artist_id=102, user=COMANAGER, db=seeded)
    assert out["can_manage"] is False
    assert out["can_reuse"] is False, "nothing is on offer to them"
    assert [o["artist_name"] for o in out["options"]] == ["Band One"], (
        "and yet there IS something an owner would be offered")


def test_a_demoted_owner_cannot_keep_control_of_the_bank_details(seeded):
    """An ownership transfer demotes the old owner to `admin` in
    `entity_users`. Roles are deliberately not consulted: someone who has
    just handed an act over must not keep its payout account."""
    seeded.execute(text("UPDATE artists SET user_id = 852 WHERE id = 102"))
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 102, 850, 'admin', 850)"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 403


def test_the_owner_cannot_source_somebody_elses_act(seeded):
    """The same-owner rule, which the owner gate does NOT subsume: the source
    act is named in the request body and is never access-checked on its own,
    so this is the only thing between a typo and another person's account."""
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 103},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 403
    assert "same account" in str(e.value.detail)
    assert _acct(seeded, 102) is None, "nothing was written"


def test_only_the_owner_can_unlink(seeded):
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 102, 852, 'manager', 850)"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.unlink_payout_account(artist_id=102, user=COMANAGER, db=seeded)
    assert e.value.status_code == 403
    assert _acct(seeded, 102) == ACCT, "still linked"


def test_only_the_owner_can_start_onboarding(seeded):
    """`create-connect-account` opens a Stripe account in the owner's name.
    The check runs before `init_stripe`, so authorization does not depend on
    whether Stripe happens to be configured in this environment."""
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 102, 852, 'manager', 850)"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.create_artist_connect_account(artist_id=102, user=COMANAGER,
                                         db=seeded)
    assert e.value.status_code == 403, (
        "403 and not 503 -- the owner check comes first")


def test_only_the_owner_can_open_the_stripe_dashboard(seeded):
    """Not a read-only view: the Express dashboard can change the bank
    account the payouts land in, which makes it the widest payment-settings
    control we hand out."""
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 101, 852, 'manager', 850)"""))
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        sc.create_artist_dashboard_link(artist_id=101, user=COMANAGER,
                                        db=seeded)
    assert e.value.status_code == 403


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


def test_an_acts_only_account_can_be_removed_and_is_recorded(seeded):
    """Until `previous_stripe_connect_account_id` existed this was refused,
    because the row would forget an `acct_...` that still exists, still costs
    and may still hold money. Recording it is the better answer -- and the
    owner asked for a Remove option: *"this puts them back into the checklist
    popup, can't ask for preferred, book gigs, etc"*."""
    out = sc.unlink_payout_account(artist_id=101, user=OWNER, db=seeded)
    assert out["removed"] is True and out["was_shared"] is False
    assert _acct(seeded, 101) is None
    row = seeded.execute(text(
        """SELECT COALESCE(stripe_connect_onboarding_complete, 0) AS done,
                  previous_stripe_connect_account_id AS prev
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=101""")).mappings().first()
    assert int(row["done"]) == 0, (
        "the flag the booking gate and the checklist read has to come down, "
        "or Remove removes nothing anyone can see")
    assert row["prev"] == ACCT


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

def test_the_dropdown_belongs_to_the_empty_state_only():
    """2026-11-17, the owner: *"when the user chooses a payment method, they
    shouldn't have the dropdown listed, only remove and dashboard are the
    options...then, if remove, we have the dropdown option."* So changing
    accounts is Remove-then-choose, not a second path of its own."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    row = page[page.index('id="artistConnectComplete"'):
               page.index('id="artistReuseAccount"')]
    assert 'id="artistDashboardBtn"' in row and 'id="artistRemovePayoutBtn"' in row
    assert "<select" not in row, "no dropdown beside an account already set up"

    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function loadReusablePayoutAccounts"):]
    fn = fn[:fn.index("\n}")]
    assert "!data.can_reuse || !options.length" in fn
    assert "wrap.style.display = 'none'" in fn
    assert "can_switch" not in fn, (
        "the page offers no switch control; the flag stays on the endpoint "
        "for its own tests")


def test_the_two_buttons_are_the_sites_own():
    """*"Let's make these buttons like the rest of the site"* -- the venue's
    saved-card row is the precedent: ghost-outline beside danger-solid at
    0.75rem."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    row = page[page.index('id="artistConnectComplete"'):
               page.index('id="artistReuseAccount"')]
    assert 'class="btn ghost-outline"' in row
    assert 'class="btn danger-solid"' in row
    assert "color:#f87171" not in row, "no hand-rolled red"
    venue = pathlib.Path(ROOT, "app/venue-create-gigs.html").read_text()
    assert 'class="btn danger-solid"' in venue, "the venue's Remove, matched"


def test_every_control_explains_itself_on_hover():
    """*"add hover text that explains to the user what these do"*.
    `data-tooltip`, not `title`: gf-tooltip.js stashes and restores `title`
    around a hover, so a tooltip rewritten from JS would be put back."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    card = page[page.index('id="artistConnectNotSetup"'):
                page.index('id="artistPayoutOwnerOnly"')]
    for el in ('id="artistConnectBtn"', 'id="artistDashboardBtn"',
               'id="artistRemovePayoutBtn"', 'id="artistReuseSelect"'):
        tag = card[card.index(el):]
        tag = tag[:tag.index(">")]
        assert "data-tooltip" in tag, el
        assert "title=" not in tag, el


def test_the_remove_tooltip_grows_when_there_is_an_account_to_pick():
    """*"the hover text over 'remove' can add that explanation if the user has
    multiple artists to choose from."* -- so only then."""
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function loadReusablePayoutAccounts"):]
    fn = fn[:fn.index("\n}")]
    assert "_REMOVE_TIP_BASE + _REMOVE_TIP_SWITCH" in fn
    assert "data.has_own_account && options.length" in fn
    assert "setAttribute('data-tooltip', _REMOVE_TIP_BASE)" in fn, (
        "reset first, or the long version sticks after the account is linked")


def test_the_dropdown_is_dark_and_sized_to_its_contents():
    """*"make it smaller width, just big enough for the longest text inside it
    AND, it's white, should be dark like the rest of the site's dropdown
    menus."*"""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    tag = page[page.index('id="artistReuseSelect"'):]
    tag = tag[:tag.index(">")]
    assert 'class="gf-dark-select"' in tag
    for pinned in ("width", "min-width", "max-width"):
        assert pinned not in tag, (
            "a select with no width set is exactly as wide as its longest "
            "option, which is the ask")
    css = page[page.index(".gf-dark-select {"):]
    css = css[:css.index("}")]
    assert "color-scheme: dark" in css, (
        "what actually darkens the native popup list -- styling <option> "
        "alone does nothing on most platforms")
    assert "var(--card)" in css and "var(--text)" in css
    assert "width: auto" in css, (
        "BOTH gigsfill.css and gigsfill-modern.css set `select "
        "{ width: 100% }`; without this the box spans the card and pushes "
        "the button onto the next line")
    assert "background-color" in css and "background:" not in css, (
        "the shorthand would wipe the site's own chevron, which is a "
        "background-image on `select`")
    # And the site really does force that width, so the override is not
    # cargo cult -- if the global rule ever goes, this says so.
    for sheet in ("app/static/css/gigsfill.css",
                  "app/static/css/gigsfill-modern.css"):
        assert "width: 100%" in pathlib.Path(ROOT, sheet).read_text()


def test_the_dropdown_has_a_button_to_commit_it():
    """2026-11-17, the owner: *"i had you remove the button to lock in the
    dropdown payment method, add it back but make it a button."* So: one
    dropdown, one site-styled button, and the click is the confirmation --
    no dialog stacked on top of a deliberate press."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    panel = page[page.index('id="artistReuseAccount"'):
                 page.index('id="artistPayoutOwnerOnly"')]
    rendered = re.sub(r"<!--.*?-->", "", panel, flags=re.S)
    assert 'onclick="artistUseChosenAccount()"' in rendered
    assert 'class="btn ghost-outline"' in rendered, "the site's own style"
    assert "Use This Account" in rendered, "capitalised, as asked"
    assert "onchange=" not in rendered, (
        "the button commits it, so a stray arrow key over the select cannot")
    assert rendered.count("<button") == 1

    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function artistUseChosenAccount"):]
    fn = fn[:fn.index("\n}")]
    assert "if (!sourceId) {" in fn, (
        "the first row is a prompt; pressing the button on it has to say so "
        "rather than read as a dead button")
    assert "switch" not in fn, "a first setup is not a switch"


def test_the_control_comes_back_after_a_failure():
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function artistUseChosenAccount"):]
    fn = fn[:fn.index("\n}")]
    assert "sel.disabled = false;" in fn
    assert "btn.disabled = false;" in fn
    assert "btn.textContent = label;" in fn


def test_the_page_has_somewhere_to_say_why_there_is_no_offer():
    """The reported confusion: *"logged into Fridays Past, i have 2 other
    artists i control too...don't see the Use This Account button"* -- the act
    already had its own account and nothing on screen said so."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    assert 'id="artistReuseBlocked"' in page
    assert 'id="artistPayoutOwnerOnly"' in page
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    assert "data.blocked_reason" in js


def test_the_payout_controls_are_hidden_from_a_comanager():
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("async function loadArtistConnectStatus"):]
    fn = fn[:fn.index("\n}")]
    for el in ("artistConnectBtn", "artistConnectPendingBtn",
               "artistDashboardBtn", "artistPayoutOwnerOnly"):
        assert el in fn, el
    assert "data.can_manage !== false" in fn, (
        "an older cached response must not lock the owner out")


def test_the_panel_says_both_acts_share_the_one_account():
    """Nobody should be surprised later about where the money lands -- on the
    panel, and again in the dialog that picking an act opens."""
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    block = page[page.index('id="artistReuseAccount"'):
                 page.index('id="artistPayoutOwnerOnly"')]
    assert "payouts land in that one account" in block
    tag = page[page.index('id="artistReuseBtn"'):]
    tag = tag[:tag.index(">")]
    assert "land in that one account" in tag, (
        "and again in the button's own hover text, which is where the "
        "confirmation dialog used to say it")


# ── switching an act that is already set up ───────────────────────────────
#
# 2026-11-17, the owner: *"logged into Fridays Past, i have 2 other artists i
# control too...don't see the Use This Account button"* -- all three of those
# acts had been set up separately, so the first pass's "never over an existing
# account" rule meant the feature was invisible to the very user who asked
# for it. Switching is now allowed when nothing is in flight.

def _own_account(db, artist_id, acct="acct_itsOwn"):
    db.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', :a, :c, 1)"""), {"a": artist_id, "c": acct})
    db.commit()


def _owed_payout(db, artist_id, status="scheduled"):
    """A payout this act is owed that has not gone out yet."""
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (9000, 850, 'Somewhere')"))
    db.execute(text("INSERT OR IGNORE INTO gigs (id, venue_id, date) "
                    "VALUES (9100, 9000, '2026-11-01')"))
    db.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (9100, :a, 851, 850, 20000, 20000, 19000, 1000,
                    'artist_payout', :s)"""),
        {"a": artist_id, "s": status})
    db.commit()


def test_an_act_set_up_separately_can_be_switched(seeded):
    _own_account(seeded, 102)
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["has_own_account"] is True
    assert out["can_reuse"] is False, "not a first setup"
    assert out["can_switch"] is True
    assert [o["artist_name"] for o in out["options"]] == ["Band One"]
    assert out["blocked_reason"] is None


def test_switching_moves_the_pointer_and_keeps_the_old_account(seeded):
    """The old `acct_...` still exists on Stripe and may still hold a
    balance, so it is recorded rather than forgotten."""
    _own_account(seeded, 102)
    out = sc.reuse_payout_account(artist_id=102,
                                  data={"source_artist_id": 101,
                                        "switch": True},
                                  user=OWNER, db=seeded)
    assert out["ok"] is True and out["switched"] is True
    assert _acct(seeded, 102) == ACCT
    assert seeded.execute(text(
        """SELECT previous_stripe_connect_account_id
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=102""")
    ).scalar() == "acct_itsOwn"


def test_a_switch_has_to_be_asked_for(seeded):
    """Without `switch: true` the plain link call still refuses, so nothing
    moves an existing account by accident."""
    _own_account(seeded, 102)
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 409
    assert "confirmed" in str(e.value.detail)
    assert _acct(seeded, 102) == "acct_itsOwn"


def test_a_switch_is_refused_while_a_payout_is_owed(seeded):
    """The payout sweep resolves the destination LATE -- it reads this column
    when it runs -- so moving the pointer now would send money this act has
    already earned to the other account."""
    _own_account(seeded, 102)
    _owed_payout(seeded, 102)
    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=102,
                                data={"source_artist_id": 101,
                                      "switch": True},
                                user=OWNER, db=seeded)
    assert e.value.status_code == 409
    assert "hasn't gone out yet" in str(e.value.detail)
    assert _acct(seeded, 102) == "acct_itsOwn", "nothing moved"


def test_the_page_is_told_why_remove_will_not_work_yet(seeded):
    """Said before the button is clicked rather than after it fails. It does
    not depend on there being another account to pick: an act with a payout on
    the way cannot be removed either way."""
    _own_account(seeded, 102)
    _owed_payout(seeded, 102)
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["can_switch"] is False
    assert out["blocked_reason"] and "removed" in out["blocked_reason"]


def test_the_hint_stays_away_when_nothing_is_owed(seeded):
    _own_account(seeded, 102)
    assert sc.reusable_payout_accounts(
        artist_id=102, user=OWNER, db=seeded)["blocked_reason"] is None


def test_a_sole_act_with_a_payout_on_the_way_is_told_too(seeded):
    """The hint is about removal, so it is owed even to a user with no other
    act to point at."""
    seeded.execute(text("DELETE FROM artists WHERE id = 101"))
    seeded.commit()
    _own_account(seeded, 102)
    _owed_payout(seeded, 102)
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["options"] == []
    assert out["blocked_reason"], (
        "nothing to switch to, but Remove is still blocked, and saying so is "
        "the whole point of the line")


def test_a_payout_already_sent_does_not_block_a_switch(seeded):
    """`transferred` money has left to the old account and has a
    `stripe_transfer_id` to prove it. Treating it as in flight would park a
    multi-act user permanently."""
    _own_account(seeded, 102)
    _owed_payout(seeded, 102, status="transferred")
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["can_switch"] is True


def test_a_legacy_payout_row_blocks_too(seeded):
    """Old rows carry no `artist_id` and the sweep falls back to
    `to_user_id`, which fans out across every act the user owns -- so such a
    row could be routed here. Counted, for the same fail-closed reason."""
    _own_account(seeded, 102)
    seeded.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                        "VALUES (9000, 850, 'Somewhere')"))
    seeded.execute(text("INSERT OR IGNORE INTO gigs (id, venue_id, date) "
                        "VALUES (9101, 9000, '2026-11-02')"))
    seeded.execute(text("""INSERT INTO transactions
            (gig_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (9101, 851, 850, 20000, 20000, 19000, 1000,
                    'artist_payout', 'pending_transfer')"""))
    seeded.commit()
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["can_switch"] is False


def test_an_act_already_on_the_shared_account_is_offered_nothing(seeded):
    """Nothing to switch to, and "switch" would be nonsense."""
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    out = sc.reusable_payout_accounts(artist_id=102, user=OWNER, db=seeded)
    assert out["already_shared"] is True
    assert out["can_switch"] is False and out["can_reuse"] is False
    assert out["options"] == []
    assert out["blocked_reason"] is None


def test_unlinking_is_refused_while_a_payout_is_owed(seeded):
    """An act with no payout account has nowhere for an owed payout to go --
    the sweep would skip the row every hour, silently."""
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    _owed_payout(seeded, 102)
    with pytest.raises(HTTPException) as e:
        sc.unlink_payout_account(artist_id=102, user=OWNER, db=seeded)
    assert e.value.status_code == 409
    assert _acct(seeded, 102) == ACCT


def test_unlinking_keeps_a_record_of_the_account(seeded):
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    sc.unlink_payout_account(artist_id=102, user=OWNER, db=seeded)
    assert seeded.execute(text(
        """SELECT previous_stripe_connect_account_id
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=102""")).scalar() == ACCT


def test_money_in_flight_fails_closed(seeded):
    """A guard that cannot read the database has proved nothing. The cost of a
    false "yes, money is moving" is a refusal the owner retries later; the
    cost of a false "no" is a payout sent to the wrong bank."""
    from backend.services import money_in_flight as mif

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no such table: transactions")

    assert mif.unsent_artist_payouts(_Broken(), 102) >= 1
    assert mif.uncharged_venue_charges(_Broken(), 9000) >= 1

    # And the switch refuses on the back of that answer.
    _own_account(seeded, 102)
    import backend.routes.stripe_connect as _sc

    real = mif.unsent_artist_payouts

    def _boom(db, artist_id):
        return real(_Broken(), artist_id)

    mif.unsent_artist_payouts = _boom
    try:
        with pytest.raises(HTTPException) as e:
            _sc.reuse_payout_account(artist_id=102,
                                     data={"source_artist_id": 101,
                                           "switch": True},
                                     user=OWNER, db=seeded)
        assert e.value.status_code == 409
    finally:
        mif.unsent_artist_payouts = real
    assert _acct(seeded, 102) == "acct_itsOwn"


def test_the_panel_runs_against_a_real_dom():
    """tests/js/payout_reuse_dom.js drives the real script and the real
    markup: the confirm step, the two sets of words, and the co-manager
    view."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/payout_reuse_dom.js"],
                         capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ── the status endpoint ───────────────────────────────────────────────────

def test_connect_status_is_not_readable_by_strangers(seeded):
    """It had no access check at all: any signed-in user could read any act's
    `acct_...` id, bank name and last 4 by walking artist ids."""
    with pytest.raises(HTTPException) as e:
        sc.get_artist_connect_status(artist_id=101, user=OTHER, db=seeded)
    assert e.value.status_code == 403


def test_connect_status_tells_the_page_who_may_manage(seeded):
    """Band Two has no account, so this is the early return -- which has to
    carry the flag too, or the page shows a co-manager a Connect button."""
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', 102, 852, 'manager', 850)"""))
    seeded.commit()
    assert sc.get_artist_connect_status(
        artist_id=102, user=COMANAGER, db=seeded)["can_manage"] is False
    assert sc.get_artist_connect_status(
        artist_id=102, user=OWNER, db=seeded)["can_manage"] is True


def test_the_account_id_is_not_in_the_status_either(seeded):
    out = sc.get_artist_connect_status(artist_id=102, user=OWNER, db=seeded)
    assert "account_id" not in out


# ── removing it ───────────────────────────────────────────────────────────
#
# 2026-11-17, the owner: *"they can't remove payment option if they have
# booked gigs with venues that will pay them through gigsfill. if venues pay
# themselves, they can remove payment method. but any booked gig with venue
# that needs to pay them, can't remove until after gig is finished and payment
# is finalized."*

# `_BOOKED_AHEAD` filters `g.date >= date('now', '-1 day')`, so a LITERAL
# date here is a test with an expiry. It was "2026-12-24" and went stale on
# 2026-12-26: the two "a booking holds the account in place" cases started
# failing, and -- worse -- the self-pay, free-trial and cancelled cases
# began passing for the wrong reason, because removal then succeeded
# whatever the billing mode said. Built from the real UTC date because
# `date('now')` is UTC and no Python patch can reach it.
def _future_date(days=7):
    return (_dt.datetime.now(_dt.timezone.utc).date()
            + _dt.timedelta(days=days)).isoformat()


def _booked_gig(db, artist_id, venue_id=9000, gig_id=9300,
                date=None, slot=True):
    date = date or _future_date()
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (:v, 850, 'Somewhere')"), {"v": venue_id})
    db.execute(text("""INSERT OR IGNORE INTO gigs (id, venue_id, date, status,
                                                   artist_id)
                       VALUES (:g, :v, :d, 'booked', :a)"""),
               {"g": gig_id, "v": venue_id, "d": date,
                "a": None if slot else artist_id})
    if slot:
        db.execute(text("""INSERT INTO gig_slots (gig_id, artist_id, status,
                                                  slot_number)
                           VALUES (:g, :a, 'booked', 1)"""),
                   {"g": gig_id, "a": artist_id})
    db.commit()


def _self_pay(db, venue_id=9000):
    """Self-pay as production records it: the override row AND a history row.
    `billing_mode.mode_at` reads the history, and a venue with none has never
    changed anything -- so without it the mode reads full_service, which is
    the trap the schema backfill exists for."""
    from backend.services.billing_mode import record_change, SELF_PAY
    db.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended, billing_mode)
            VALUES (:v, 1, 'self_pay')"""), {"v": venue_id})
    record_change(db, venue_id, SELF_PAY, source='test',
                  when=_dt.datetime(2026, 1, 1))
    db.commit()


def _free_trial(db, venue_id=9000):
    db.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended) VALUES (:v, 1)"""), {"v": venue_id})
    db.commit()


def test_a_booked_full_service_gig_holds_the_account_in_place(seeded):
    _booked_gig(seeded, 101)
    with pytest.raises(HTTPException) as e:
        sc.unlink_payout_account(artist_id=101, user=OWNER, db=seeded)
    assert e.value.status_code == 409
    assert "pays you through GigsFill" in str(e.value.detail)
    assert _acct(seeded, 101) == ACCT


def test_a_self_pay_venues_booking_does_not(seeded):
    """The venue hands the money over itself, so no payout account is needed
    to play that night."""
    _booked_gig(seeded, 101)
    _self_pay(seeded)
    out = sc.unlink_payout_account(artist_id=101, user=OWNER, db=seeded)
    assert out["removed"] is True
    assert _acct(seeded, 101) is None


def test_a_free_trial_venues_booking_does_not_either(seeded):
    _booked_gig(seeded, 101)
    _free_trial(seeded)
    assert sc.unlink_payout_account(
        artist_id=101, user=OWNER, db=seeded)["removed"] is True


def test_a_single_slot_booking_counts_too(seeded):
    """Single-slot gigs carry the artist on `gigs.artist_id` and multi-slot
    ones on `gig_slots`; a check that reads one shape misses half the
    bookings on the platform."""
    _booked_gig(seeded, 101, slot=False)
    with pytest.raises(HTTPException) as e:
        sc.unlink_payout_account(artist_id=101, user=OWNER, db=seeded)
    assert e.value.status_code == 409


def test_a_cancelled_gig_does_not_hold_it(seeded):
    _booked_gig(seeded, 101)
    seeded.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = 9300"))
    seeded.execute(text("UPDATE gig_slots SET status = 'cancelled' "
                        "WHERE gig_id = 9300"))
    seeded.commit()
    assert sc.unlink_payout_account(
        artist_id=101, user=OWNER, db=seeded)["removed"] is True


def test_a_gig_cancelled_with_its_slot_row_left_booked_does_not_hold_it(seeded):
    """Pins the gig-level status filter on its own. The cancel paths do not
    all move both rows, and a slot still reading `booked` under a cancelled
    gig is not a night anyone is being paid for."""
    _booked_gig(seeded, 101)
    seeded.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = 9300"))
    seeded.commit()
    assert seeded.execute(text(
        "SELECT status FROM gig_slots WHERE gig_id = 9300")).scalar() == 'booked'
    assert sc.unlink_payout_account(
        artist_id=101, user=OWNER, db=seeded)["removed"] is True


def test_a_gig_long_past_does_not_hold_it(seeded):
    """Once the night is over and the payment has gone out, the option comes
    back -- an unsent payout is the thing that still blocks, not the history."""
    _booked_gig(seeded, 101, date="2026-01-05")
    assert sc.unlink_payout_account(
        artist_id=101, user=OWNER, db=seeded)["removed"] is True


def test_another_acts_booking_is_not_this_acts_problem(seeded):
    _booked_gig(seeded, 102)
    assert sc.unlink_payout_account(
        artist_id=101, user=OWNER, db=seeded)["removed"] is True


def test_the_bookings_check_fails_closed(seeded):
    from backend.services import money_in_flight as mif

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no such table: gig_slots")

    assert mif.full_service_bookings_ahead(_Broken(), 101) >= 1


def test_removing_a_shared_account_leaves_the_other_act_alone(seeded):
    sc.reuse_payout_account(artist_id=102, data={"source_artist_id": 101},
                            user=OWNER, db=seeded)
    out = sc.unlink_payout_account(artist_id=102, user=OWNER, db=seeded)
    assert out["was_shared"] is True
    assert _acct(seeded, 102) is None
    assert _acct(seeded, 101) == ACCT


def test_the_remove_button_says_what_it_costs():
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    fn = js[js.index("function artistRemovePayoutAccount"):]
    fn = fn[:fn.index("async function _artistDoRemove")]
    assert "showStyledModal" in fn, "it confirms first"
    for phrase in ("book gigs", "preferred"):
        assert phrase in fn, phrase
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    assert 'id="artistRemovePayoutBtn"' in page
    status = js[js.index("async function loadArtistConnectStatus"):]
    status = status[:status.index("\n}")]
    assert "artistRemovePayoutBtn" in status, (
        "owner-only, like every other control on that card")
