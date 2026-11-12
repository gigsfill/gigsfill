"""A venue chooses who pays the artist, and is told what that does.

2026-11-12. `venue_payment_overrides.billing_mode` has existed since
2026-11-09 but only an admin could set it. The feature video says the
venue chooses, so now it does — and the moment a support action becomes a
self-service toggle, the thing that was merely latent becomes a footgun.

The latent thing: `payments_suspended` is set by BOTH a free trial and
self-pay, and the payout scheduler read that column alone. A venue with
gigs already booked under full service, switching to self-pay, had every
scheduled charge marked 'suspended' with a note reading "Free trial venue
— direct payment". The artists had accepted gigs GigsFill promised to pay
for. Nobody would have been told.
"""
import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.payout_scheduler import suspends_charge
from backend.routes import venues as vr


class FakeUser:
    def __init__(self, uid):
        self.id = uid


class FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def put(venue_id, mode, db, uid=2):
    return asyncio.run(vr.set_venue_billing_mode(
        venue_id, FakeRequest({"mode": mode}), user=FakeUser(uid), db=db))


def get(venue_id, db, uid=2):
    return vr.get_venue_billing_mode(venue_id, user=FakeUser(uid), db=db)


def settings(db, **kv):
    for k, v in kv.items():
        # The fixture seeds some of these already, so upsert.
        db.execute(text(
            "INSERT OR REPLACE INTO platform_settings (setting_key, setting_value) "
            "VALUES (:k, :v)"), {"k": k, "v": str(v)})
    db.commit()


def give_card(db, venue_id=20, pm="pm_live_1"):
    db.execute(text(
        "INSERT INTO entity_payment_settings (entity_type, entity_id, "
        "stripe_payment_method_id) VALUES ('venue', :v, :pm)"),
        {"v": venue_id, "pm": pm})
    db.commit()


# ── the bug this feature would have shipped ───────────────────────────────

def test_a_free_trial_still_suspends_a_scheduled_charge():
    """Unchanged behaviour, and the reason the column is ambiguous at all."""
    assert suspends_charge({"payments_suspended": 1, "billing_mode": None}) is True
    assert suspends_charge({"payments_suspended": 1, "billing_mode": ""}) is True


def test_self_pay_does_not_suspend_a_charge_booked_before_the_switch():
    """The whole point. A venue_charge can only reach the payout loop if it
    was created under full service — a self-pay booking writes
    transaction_type='self_pay_fee', status='fee_accrued', which that
    query cannot select. So this row is a promise to an artist."""
    assert suspends_charge({"payments_suspended": 1,
                            "billing_mode": "self_pay"}) is False


def test_a_hand_edited_billing_mode_still_counts_as_self_pay():
    for spelling in ("Self_Pay", " SELF_PAY ", "self_pay\n"):
        assert suspends_charge({"payments_suspended": 1,
                                "billing_mode": spelling}) is False, spelling


def test_a_venue_with_no_override_row_is_never_suspended():
    assert suspends_charge(None) is False
    assert suspends_charge({"payments_suspended": 0, "billing_mode": None}) is False


def test_the_scheduler_calls_the_predicate_rather_than_reading_the_column():
    """A second copy of this condition in the loop is how it drifts back."""
    from pathlib import Path
    src = Path(vr.__file__).resolve().parents[2] / "backend/payout_scheduler.py"
    body = src.read_text()
    assert "if suspends_charge(free_trial_check):" in body
    assert body.count('free_trial_check["payments_suspended"]') == 1


# ── what the panel quotes ─────────────────────────────────────────────────

def test_both_prices_come_from_platform_settings(db, seed_entities):
    settings(db, platform_fee_tiers="100000:10,250000:7.5,0:5",
             platform_fee_venue_percent="100", platform_fee_artist_percent="0",
             platform_min_fee="5", self_pay_fee_type="flat", self_pay_flat_fee="5")
    out = get(20, db)
    assert out["full_service"]["rate_percent"] == 10.0
    assert out["full_service"]["example_fee_dollars"] == 30.0   # 10% of $300
    assert out["self_pay"]["summary"] == "$5.00 per booking"
    assert out["self_pay"]["example_fee_dollars"] == 5.0


def test_changing_the_admin_setting_changes_the_panel(db, seed_entities):
    settings(db, platform_fee_tiers="100000:10,0:5",
             platform_fee_venue_percent="100", platform_fee_artist_percent="0",
             platform_min_fee="5", self_pay_fee_type="percent",
             self_pay_fee_percent="7")
    out = get(20, db)
    assert out["self_pay"]["summary"] == "7% of gig pay"
    assert out["self_pay"]["example_fee_dollars"] == 21.0        # 7% of $300


def test_the_panel_quotes_the_rate_not_the_venues_share(db, seed_entities):
    """The mistake the homepage made for months: venue_percent is a SHARE
    of the fee (100, because artists are free), not the rate."""
    settings(db, platform_fee_tiers="100000:10,0:5",
             platform_fee_venue_percent="100", platform_fee_artist_percent="0")
    assert get(20, db)["full_service"]["rate_percent"] == 10.0


# ── switching ─────────────────────────────────────────────────────────────

def test_self_pay_needs_a_card_because_the_fees_are_billed_to_one(db, seed_entities):
    with pytest.raises(HTTPException) as e:
        put(20, "self_pay", db)
    assert e.value.status_code == 400
    assert "payment method" in e.value.detail.lower()


def test_switching_to_self_pay_sets_both_columns(db, seed_entities):
    give_card(db)
    assert put(20, "self_pay", db)["changed"] is True
    row = db.execute(text(
        "SELECT payments_suspended, billing_mode, billing_mode_set_by "
        "FROM venue_payment_overrides WHERE venue_id = 20")).mappings().first()
    assert row["payments_suspended"] == 1
    assert row["billing_mode"] == "self_pay"
    assert row["billing_mode_set_by"] == 2
    assert get(20, db)["mode"] == "self_pay"


def test_switching_back_clears_the_mode_without_deleting_admins_work(db, seed_entities):
    """The admin endpoint DELETEs the row to un-suspend. This one must not:
    the row also carries fee_pct_override and the zero-pay counters, and a
    venue flipping a preference cannot be allowed to wipe them."""
    give_card(db)
    put(20, "self_pay", db)
    db.execute(text(
        "UPDATE venue_payment_overrides SET fee_pct_override = 12.5, "
        "notes = 'watch this one', zero_pay_booking_count = 3 WHERE venue_id = 20"))
    db.commit()

    put(20, "full_service", db)
    row = db.execute(text(
        "SELECT payments_suspended, billing_mode, fee_pct_override, notes, "
        "zero_pay_booking_count FROM venue_payment_overrides WHERE venue_id = 20"
    )).mappings().first()
    assert row is not None, "the row must survive"
    assert not row["payments_suspended"]
    assert row["billing_mode"] is None
    assert row["fee_pct_override"] == 12.5
    assert row["notes"] == "watch this one"
    assert row["zero_pay_booking_count"] == 3


def test_a_free_trial_venue_cannot_change_its_own_billing(db, seed_entities):
    db.execute(text(
        "INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
        "VALUES (20, 1)"))
    db.commit()
    assert get(20, db)["mode"] == "free_trial"
    assert get(20, db)["changeable"] is False
    with pytest.raises(HTTPException) as e:
        put(20, "self_pay", db)
    assert e.value.status_code == 409


def test_switching_cannot_lift_a_suspension_for_non_payment(db, seed_entities):
    """Non-payment suspends `venues.payment_status`, a different column
    from the override row. If this endpoint touched it, the billing
    preference would be a way to un-suspend yourself."""
    give_card(db)
    db.execute(text(
        "UPDATE venues SET payment_status = 'suspended', "
        "payment_suspension_reason = 'Self-pay invoice unpaid' WHERE id = 20"))
    db.commit()
    put(20, "self_pay", db)
    put(20, "full_service", db)
    assert db.execute(text(
        "SELECT payment_status FROM venues WHERE id = 20")).scalar() == "suspended"


def test_setting_the_same_mode_twice_is_not_a_change(db, seed_entities):
    give_card(db)
    put(20, "self_pay", db)
    assert put(20, "self_pay", db)["changed"] is False


def test_an_unknown_mode_is_refused(db, seed_entities):
    for bad in ("free_trial", "", "SELFPAY", "none"):
        with pytest.raises(HTTPException) as e:
            put(20, bad, db)
        assert e.value.status_code == 400, bad


def test_a_venue_cannot_set_another_venues_billing(db, seed_entities):
    give_card(db, 21)
    with pytest.raises(HTTPException) as e:
        put(21, "self_pay", db, uid=2)      # user 2 owns venue 20, not 21
    assert e.value.status_code == 403


# ── what the warning has to say ───────────────────────────────────────────

def test_it_counts_the_gigs_gigsfill_has_promised_to_pay(db, seed_booked_gig):
    """seed_booked_gig leaves a 'pending' venue charge on a future gig."""
    give_card(db)
    mf = get(20, db)["mid_flight"]
    assert mf["gigsfill_pays_gigs"] == 1
    assert mf["gigsfill_pays_cents"] == 18000


def test_a_past_gig_is_not_counted_as_mid_flight(db, seed_booked_gig):
    db.execute(text("UPDATE gigs SET date = '2020-01-01' WHERE id = 100"))
    db.commit()
    assert get(20, db)["mid_flight"]["gigsfill_pays_gigs"] == 0


def test_a_charge_already_taken_is_not_counted(db, seed_booked_gig):
    db.execute(text("UPDATE transactions SET status = 'paid' WHERE id = 1000"))
    db.commit()
    assert get(20, db)["mid_flight"]["gigsfill_pays_gigs"] == 0


def test_it_counts_fees_accrued_but_not_yet_invoiced(db, seed_booked_gig):
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "amount_cents, venue_charge_cents, artist_payout_cents, commission_cents, "
        "transaction_type, status) VALUES "
        "(100, 2, 1, 10, 20000, 500, 20000, 500, 'self_pay_fee', 'fee_accrued')"))
    db.commit()
    mf = get(20, db)["mid_flight"]
    assert mf["accrued_fee_count"] == 1
    assert mf["accrued_fee_cents"] == 500


def test_a_fee_already_on_an_invoice_is_not_still_owed(db, seed_booked_gig):
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "amount_cents, venue_charge_cents, artist_payout_cents, commission_cents, "
        "transaction_type, status, self_pay_invoice_id) VALUES "
        "(100, 2, 1, 10, 20000, 500, 20000, 500, 'self_pay_fee', 'fee_accrued', 7)"))
    db.commit()
    assert get(20, db)["mid_flight"]["accrued_fee_count"] == 0


def test_the_switch_response_carries_the_counts_for_the_confirmation(db, seed_booked_gig):
    give_card(db)
    out = put(20, "self_pay", db)
    assert out["mid_flight"]["gigsfill_pays_gigs"] == 1


# ── the banner above the panel ────────────────────────────────────────────

def test_the_payments_tab_quotes_a_rate_not_the_venues_share():
    """Found in a render of the new panel, 2026-11-12: the banner at the top
    of every venue's Payments tab read "a GigsFill service fee of 100%".

    /api/stripe/config returns `platform_fee_percent` = resolve_percents()[0],
    which is the venue's SHARE of the fee — 100, because artists are free.
    The rate comes from the tier schedule. Exactly the mistake the homepage
    made until 2026-11-11, in a second place."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1]
          / "app/static/js/venue-stripe-payment.js").read_text()
    fn = js[js.index("async function loadVenueCard"):]
    fn = fn[:fn.index("\n}")]
    assert "/api/pricing" in fn
    assert "venue_rate_percent" in fn
    assert "cfg.platform_fee_percent" not in fn


def test_the_banner_has_no_stray_percent_sign_left_in_the_markup():
    """The span now carries its own '%', and the rate may be followed by a
    minimum — '10% ($5 minimum)%.' was the first attempt."""
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1]
            / "app/venue-create-gigs.html").read_text()
    assert 'service fee of <span id="venueFeePercent">…</span>.' in html
    assert 'id="venueFeePercent">…</span>%' not in html


# ── the words on the panel ────────────────────────────────────────────────

def panel_js():
    from pathlib import Path
    return (Path(__file__).resolve().parents[1]
            / "app/static/js/venue-billing-mode.js").read_text()


def test_the_full_service_pill_names_the_gig_fee_as_well_as_ours():
    """The owner, 2026-11-12: "10% of the gig fee ($5 minimum)" has to become
    "Your published Gig Fee + 10% of Gig Fee ($5 minimum)". The card is
    charged the artist's pay AND our fee, and the first phrasing read as
    though the fee were the whole charge — understating it by an order of
    magnitude."""
    js = panel_js()
    assert 'Your published Gig Fee + " + rate + "% of Gig Fee' in js
    assert '"% of the gig fee"' not in js


def test_no_price_is_written_into_the_panel():
    """Both numbers follow platform_settings. A literal here is how the
    panel and the invoice come apart."""
    js = panel_js()
    for literal in ('"10%', "'10%", '"$5', "'$5", '"5%', "'5%"):
        assert literal not in js, literal


def test_the_panel_spells_check_the_american_way():
    js = panel_js()
    assert "cash, check," in js
    assert "cheque" not in js


def test_saving_does_not_raise_a_success_dialog():
    """The radio and the price pill have already moved by then; a modal
    that only restates the screen is one more thing to dismiss (the owner,
    2026-11-12). The failure path keeps its dialog."""
    js = panel_js()
    assert '"Saved"' not in js
    assert '"Could not change this"' in js
