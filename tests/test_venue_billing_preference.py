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


# ── which arrangement governs a gig ───────────────────────────────────────
#
# The rule, set by the owner 2026-11-12: the arrangement in force when the
# gig ENDS governs that gig. "If the gig ends at 10pm, they have until
# 9:59pm to change that setting and the site should honor it."
#
# This REPLACED an earlier rule — "gigs already booked keep the arrangement
# they were booked under" — which protected artists from a late switch but
# made the day-of reminder useless: a reminder you cannot act on is noise.
# What makes the late switch safe instead is that the artist is told, and
# that nothing has moved yet (the card is charged the day AFTER the gig).


def test_a_venue_with_no_history_is_on_full_service():
    """The default, and why the schema backfills a row for every venue
    already on self-pay: without it every past moment reads full_service
    and a card gets charged that was never meant to be."""
    from datetime import datetime
    from backend.services import billing_mode as bm

    class _Db:
        def execute(self, *a, **k):
            class _R:
                def mappings(self2):
                    class _M:
                        def first(self3): return None
                    return _M()
            return _R()
    assert bm.mode_at(_Db(), 20, datetime(2026, 11, 12)) == bm.FULL_SERVICE


def test_the_mode_at_a_moment_is_the_one_in_force_then(db, seed_entities):
    from datetime import datetime
    from backend.services import billing_mode as bm
    bm.record_change(db, 20, "self_pay", when=datetime(2026, 11, 10, 12, 0))
    bm.record_change(db, 20, "full_service", when=datetime(2026, 11, 11, 12, 0))
    db.commit()
    assert bm.mode_at(db, 20, datetime(2026, 11, 9)) == bm.FULL_SERVICE
    assert bm.mode_at(db, 20, datetime(2026, 11, 10, 18, 0)) == bm.SELF_PAY
    assert bm.mode_at(db, 20, datetime(2026, 11, 12)) == bm.FULL_SERVICE


def test_two_changes_after_the_gig_do_not_reach_back(db, seed_entities):
    """Why there is a history table rather than one `billing_mode_set_at`
    column: with a single timestamp, a venue that changes twice makes the
    last-known value unreconstructable."""
    from datetime import datetime
    from backend.services import billing_mode as bm
    gig_end = datetime(2026, 11, 10, 22, 0)
    bm.record_change(db, 20, "self_pay", when=datetime(2026, 11, 10, 21, 59))
    bm.record_change(db, 20, "full_service", when=datetime(2026, 11, 10, 23, 0))
    bm.record_change(db, 20, "self_pay", when=datetime(2026, 11, 11, 9, 0))
    db.commit()
    assert bm.mode_at(db, 20, gig_end) == bm.SELF_PAY


def test_the_9_59_rule(db, seed_entities):
    """The owner's own example, as a test."""
    from datetime import datetime
    from backend.services import billing_mode as bm
    ends = datetime(2026, 11, 10, 22, 0)
    bm.record_change(db, 20, "self_pay", when=datetime(2026, 11, 10, 21, 59))
    db.commit()
    assert bm.mode_at(db, 20, ends) == bm.SELF_PAY, "9:59 counts"

    bm.record_change(db, 20, "full_service", when=datetime(2026, 11, 10, 22, 1))
    db.commit()
    assert bm.mode_at(db, 20, ends) == bm.SELF_PAY, "22:01 is too late"


def test_a_gig_running_past_midnight_ends_the_next_day(db, seed_entities):
    """10pm-1am ends at 1am TOMORROW. Treating it as the same day would end
    the gig twenty-one hours early and put a venue's change on the wrong
    side of it."""
    from backend.services import billing_mode as bm
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status) "
        "VALUES (900, 20, '2026-11-20', '22:00', '01:00', 300, 'booked')"))
    db.commit()
    end = bm.gig_end_utc(db, 900)
    # 1am on the 21st, New York (UTC-5 in November) -> 06:00 UTC.
    assert end.strftime("%Y-%m-%d %H:%M") == "2026-11-21 06:00", end


def test_an_ordinary_evening_gig_ends_the_same_day(db, seed_entities):
    from backend.services import billing_mode as bm
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status) "
        "VALUES (901, 20, '2026-11-20', '20:00', '23:00', 300, 'booked')"))
    db.commit()
    assert bm.gig_end_utc(db, 901).strftime("%Y-%m-%d %H:%M") == "2026-11-21 04:00"


def test_a_free_trial_is_not_a_billing_mode(db, seed_entities):
    """It shares payments_suspended with self-pay and is told apart by
    billing_mode being NULL. It never enters the history."""
    from backend.services import billing_mode as bm
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (20, 1)"))
    db.commit()
    assert bm.is_free_trial(db, 20) is True
    db.execute(text("UPDATE venue_payment_overrides SET billing_mode = 'self_pay' "
                    "WHERE venue_id = 20"))
    db.commit()
    assert bm.is_free_trial(db, 20) is False


def test_the_payout_gate_only_decides_free_trial_now():
    """Self-pay is decided per gig by governing_mode, not by this row."""
    from backend.payout_scheduler import is_free_trial_row
    assert is_free_trial_row({"payments_suspended": 1, "billing_mode": None}) is True
    assert is_free_trial_row({"payments_suspended": 1, "billing_mode": "self_pay"}) is False
    assert is_free_trial_row({"payments_suspended": 1, "billing_mode": " SELF_PAY "}) is False
    assert is_free_trial_row(None) is False
    assert is_free_trial_row({"payments_suspended": 0, "billing_mode": None}) is False


def test_the_scheduler_asks_for_the_mode_at_gig_end():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "backend/payout_scheduler.py").read_text()
    assert "if governing_mode(txn[\"gig_id\"], venue_id) == \"self_pay\":" in src
    assert "convert_to_self_pay(" in src


def test_governing_mode_falls_back_to_full_service_on_error(monkeypatch):
    """Never guess self-pay on an error: that silently skips a charge an
    artist is waiting on. Full service is the recoverable direction."""
    from backend import payout_scheduler as ps
    import backend.db as bdb

    def boom():
        raise RuntimeError("no db")
    monkeypatch.setattr(bdb, "SessionLocal", boom)
    assert ps.governing_mode(1, 1) == "full_service"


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
    minimum — '10% ($5 minimum)%.' was the first attempt.

    2026-12-15: the first assertion used to require a FULL STOP straight
    after the span, which pinned the punctuation of the sentence rather
    than the rule. The sentence now continues ("…, then pay the artist
    automatically the next day") because the old one conflated the two
    sides of the money — the artist receives the Gig Pay, the venue is
    charged the Gig Pay plus the fee. The rule being tested is that the
    span follows "service fee of" and is not trailed by a stray '%', and
    that is what it checks now."""
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1]
            / "app/venue-create-gigs.html").read_text()
    assert 'service fee of <span id="venueFeePercent">…</span>' in html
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


# ── telling people, and settling the night ────────────────────────────────

@pytest.fixture
def mail(monkeypatch):
    """Intercept the transport. Nothing in a test may reach a real inbox."""
    sent = []

    def fake(self, user_email, user_id, notification_type, variables, _smtp_server=None):
        sent.append({"to": user_email, "template": notification_type,
                     "vars": dict(variables)})
        return True

    from backend.email_service import EmailService
    monkeypatch.setattr(EmailService, "send_notification_email", fake)
    return sent


def test_switching_records_the_change_in_the_history(db, seed_entities, mail):
    from backend.services import billing_mode as bm
    give_card(db)
    put(20, "self_pay", db)
    rows = db.execute(text(
        "SELECT mode, source, changed_by FROM venue_billing_mode_history "
        "WHERE venue_id = 20 ORDER BY id")).mappings().all()
    assert [r["mode"] for r in rows] == ["self_pay"]
    assert rows[0]["source"] == "venue" and rows[0]["changed_by"] == 2

    put(20, "full_service", db)
    modes = [r["mode"] for r in db.execute(text(
        "SELECT mode FROM venue_billing_mode_history WHERE venue_id = 20 "
        "ORDER BY id")).mappings().all()]
    assert modes == ["self_pay", "full_service"]


def test_artists_with_bookings_are_told_when_it_changes(db, seed_booked_gig, mail):
    """They agreed to a gig having been told how they'd be paid, and that
    has just changed under them. The amount has not."""
    give_card(db)
    db.execute(text(
        "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
        "status, artist_id) VALUES (100, 1, '20:00', '23:00', 200, 'booked', 10)"))
    db.commit()
    put(20, "self_pay", db)
    notices = [m for m in mail
               if m["template"] == "artist_payment_arrangement_changed"]
    assert notices, "the artist was not told"
    assert notices[0]["vars"]["self_pay"] == "1"
    assert notices[0]["vars"]["full_service"] == ""


def test_a_venue_with_no_bookings_emails_nobody(db, seed_entities, mail):
    give_card(db)
    put(20, "self_pay", db)
    assert [m for m in mail
            if m["template"] == "artist_payment_arrangement_changed"] == []


HOUR = 20          # 3pm in New York, after the 9am send hour


def _at(hour_utc, day_offset=0):
    """A fixed instant, and the venue's local date at that instant.

    These tests used to take the gig's date from the real `utcnow()` and
    then hand the function a DIFFERENT, forced instant. The two agree
    for most of the day and disagree either side of UTC midnight, so the
    suite went green all afternoon and red at 00:30 (2026-11-13). One
    instant, both numbers derived from it.
    """
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    now = (datetime.now(timezone.utc) + timedelta(days=day_offset)).replace(
        hour=hour_utc, minute=0, second=0, microsecond=0, tzinfo=None)
    local_date = now.replace(tzinfo=timezone.utc).astimezone(
        ZoneInfo("America/New_York")).date().isoformat()
    return now, local_date


def test_the_day_of_reminder_says_which_arrangement_tonight_is(db, seed_booked_gig, mail):
    from backend.services import billing_mode as bm
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    when, today = _at(HOUR)
    db.execute(text("UPDATE gigs SET date = :d WHERE id = 100"), {"d": today})
    db.execute(text(
        "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
        "status, artist_id) VALUES (100, 1, '20:00', '23:00', 300, 'booked', 10)"))
    db.commit()
    # 3pm New York, comfortably after the 9am send hour.
    bm.send_day_of_payment_reminders(db, now_utc=when)
    notes = [m for m in mail
             if m["template"] == "venue_payment_arrangement_reminder"]
    assert notes, "no reminder sent"
    v = notes[0]["vars"]
    assert v["full_service"] == "1" and v["self_pay"] == ""
    assert "Alice Band" in v["artist_name"]
    assert "venue_id=20" in v["settings_url"]
    # The charge named in full: the artist's pay AND the fee.
    assert "artist pay" in v["charge_label"] and "fee" in v["charge_label"]


def test_the_day_of_reminder_is_sent_once_per_gig(db, seed_booked_gig, mail):
    from backend.services import billing_mode as bm
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    when, today = _at(HOUR)
    db.execute(text("UPDATE gigs SET date = :d WHERE id = 100"), {"d": today})
    db.execute(text(
        "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
        "status, artist_id) VALUES (100, 1, '20:00', '23:00', 300, 'booked', 10)"))
    db.commit()
    for _ in range(4):                       # the loop runs every ten minutes
        bm.send_day_of_payment_reminders(db, now_utc=when)
    assert len([m for m in mail
                if m["template"] == "venue_payment_arrangement_reminder"]) == 1


def test_nothing_is_sent_before_the_morning(db, seed_booked_gig, mail):
    from backend.services import billing_mode as bm
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    when, today = _at(HOUR)
    db.execute(text("UPDATE gigs SET date = :d WHERE id = 100"), {"d": today})
    db.execute(text(
        "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
        "status, artist_id) VALUES (100, 1, '20:00', '23:00', 300, 'booked', 10)"))
    db.commit()
    # 06:00 UTC is 1am in New York.
    early, _d = _at(6)
    bm.send_day_of_payment_reminders(db, now_utc=early)
    assert [m for m in mail
            if m["template"] == "venue_payment_arrangement_reminder"] == []


def test_a_free_trial_venue_gets_no_day_of_reminder(db, seed_booked_gig, mail):
    """They pay directly too, but that is an arrangement they were walked
    through, not a switch they can throw by accident."""
    from backend.services import billing_mode as bm
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    when, today = _at(HOUR)
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (20, 1)"))
    db.execute(text("UPDATE gigs SET date = :d WHERE id = 100"), {"d": today})
    db.execute(text(
        "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
        "status, artist_id) VALUES (100, 1, '20:00', '23:00', 300, 'booked', 10)"))
    db.commit()
    bm.send_day_of_payment_reminders(db, now_utc=when)
    assert [m for m in mail
            if m["template"] == "venue_payment_arrangement_reminder"] == []


def test_both_templates_exist_and_carry_both_branches():
    from backend.email_templates import TEMPLATES
    for key in ("venue_payment_arrangement_reminder",
                "artist_payment_arrangement_changed"):
        body = TEMPLATES[key]["body"]
        assert "{{#self_pay}}" in body and "{{/self_pay}}" in body, key
        assert "{{#full_service}}" in body and "{{/full_service}}" in body, key


def test_the_reminder_renders_one_branch_at_a_time():
    """`render_template` has no inverted section, so exactly one of the two
    flags is set by the sender and the other must leave nothing behind."""
    from backend.email_templates import TEMPLATES
    from backend.scheduler import render_template
    body = TEMPLATES["venue_payment_arrangement_reminder"]["body"]
    out = render_template(body, {"self_pay": "1", "artist_name": "Alice Band"})
    assert "paying Alice Band yourself" in out
    assert "GigsFill is paying" not in out
    out2 = render_template(body, {"full_service": "1", "artist_name": "Alice Band"})
    assert "GigsFill is paying Alice Band for you" in out2
    assert "yourself" not in out2.split("Please do not pay them again")[0][-200:]
