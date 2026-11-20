"""ACH (us_bank_account) venue payments.

The invariant under test: **an ACH charge that has not settled must never
open the artist payout gate.** Artist payouts transfer only when the parent
venue_charge is in ('charged','paid','transferred'). A card charge is
synchronous so 'charged' is true the moment PaymentIntent.create returns; an
ACH debit comes back `processing`, settles over 3-5 business days, and can
still return afterwards. Marking it 'charged' early would transfer money to
the artist that GigsFill never received.

The chosen policy is to hold the payout until settlement, so these tests pin
down that `charge_processing` stays outside the gate and that the existing
stalled-transfer sweep picks the children up once the webhook flips the
parent.
"""

import re
from pathlib import Path

import pytest
from sqlalchemy import text

from backend.services import ach

PAYOUT_SCHEDULER = Path(__file__).resolve().parents[1] / "backend" / "payout_scheduler.py"
STRIPE_CONNECT = Path(__file__).resolve().parents[1] / "backend" / "routes" / "stripe_connect.py"

# The only parent states that may release an artist payout.
PAYOUT_GATE = ("charged", "paid", "transferred")


# ── the core invariant ──────────────────────────────────────────────

def test_processing_status_is_outside_the_payout_gate():
    """The whole design rests on this. If it ever becomes true, ACH charges
    would pay artists before the money actually arrives."""
    assert ach.CHARGE_PROCESSING not in PAYOUT_GATE


def test_payout_gate_in_source_still_excludes_processing():
    """Guards the SQL itself, not just the constant.

    Someone widening the gate to 'help' ACH along would silently reintroduce
    the exact risk this feature was designed around.
    """
    src = PAYOUT_SCHEDULER.read_text()
    gates = re.findall(r"p\.status IN \(([^)]*)\)", src)
    assert gates, "expected to find the parent-status gate in the stalled sweep"
    for g in gates:
        assert ach.CHARGE_PROCESSING not in g, (
            f"payout gate includes {ach.CHARGE_PROCESSING!r} — an unsettled ACH "
            f"charge would release the artist payout: {g}"
        )


def test_defense_in_depth_guard_also_excludes_processing():
    """The pre-Transfer re-read guard must reject a processing parent too."""
    src = PAYOUT_SCHEDULER.read_text()
    guards = re.findall(r'_pstatus not in \(([^)]*)\)', src)
    assert guards, "expected the pre-Transfer parent-status guard"
    for g in guards:
        assert ach.CHARGE_PROCESSING not in g


# ── PaymentIntent status classification ─────────────────────────────

@pytest.mark.parametrize("status,expected", [
    ("succeeded", "charged"),
    ("processing", "processing"),
    ("requires_payment_method", "failed"),
    ("requires_action", "failed"),
    ("requires_confirmation", "failed"),
    ("canceled", "failed"),
    ("cancelled", "failed"),
    ("", "unknown"),
    (None, "unknown"),
    ("something_new_from_stripe", "unknown"),
])
def test_classify_intent_status(status, expected):
    assert ach.classify_intent_status(status) == expected


def test_classification_is_case_and_whitespace_tolerant():
    assert ach.classify_intent_status("  SUCCEEDED  ") == "charged"
    assert ach.classify_intent_status("Processing") == "processing"


def test_only_succeeded_ever_counts_as_charged():
    """Any status we don't explicitly recognize must not bank money."""
    for status in ["processing", "requires_action", "canceled", "weird", "", None]:
        assert ach.classify_intent_status(status) != "charged"


# ── ACH detection ───────────────────────────────────────────────────

def test_detects_ach_from_payment_method_types():
    assert ach.is_ach_intent({"payment_method_types": ["us_bank_account"]})
    assert not ach.is_ach_intent({"payment_method_types": ["card"]})


def test_detects_ach_from_charge_details():
    """Webhook payloads carry the method on the charge, not the intent."""
    assert ach.is_ach_intent({
        "payment_method_types": [],
        "latest_charge": {"payment_method_details": {"us_bank_account": {"last4": "6789"}}},
    })


def test_non_ach_and_malformed_inputs_are_safe():
    assert not ach.is_ach_intent(None)
    assert not ach.is_ach_intent({})
    assert not ach.is_ach_intent({"payment_method_types": None})
    assert not ach.is_ach_intent({"latest_charge": None})
    assert not ach.is_ach_intent(object())


# ── feature flag ────────────────────────────────────────────────────

def _set_flag(db, value):
    db.execute(text("DELETE FROM platform_settings WHERE setting_key = :k"),
               {"k": ach.SETTING_KEY})
    if value is not None:
        db.execute(
            text("INSERT INTO platform_settings (setting_key, setting_value) VALUES (:k, :v)"),
            {"k": ach.SETTING_KEY, "v": value},
        )
    db.commit()


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " true "])
def test_flag_enabled_values(db, value):
    _set_flag(db, value)
    assert ach.is_enabled(db) is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "", "banana"])
def test_flag_disabled_values(db, value):
    _set_flag(db, value)
    assert ach.is_enabled(db) is False


def test_flag_absent_means_disabled(db):
    """A brand-new install must not silently accept bank payments."""
    _set_flag(db, None)
    assert ach.is_enabled(db) is False


def test_unreadable_settings_table_means_disabled():
    """A payment rail must never switch on because a query failed."""
    class Broken:
        def execute(self, *a, **kw):
            raise RuntimeError("no such table")
    assert ach.is_enabled(Broken()) is False


def test_payment_method_types_follow_the_flag(db):
    _set_flag(db, "0")
    assert ach.payment_method_types(db) == ["card"]
    _set_flag(db, "1")
    assert ach.payment_method_types(db) == ["card", ach.PM_TYPE]


# ── webhook wiring ──────────────────────────────────────────────────

def test_succeeded_webhook_only_touches_processing_rows():
    """It must not disturb card charges, which are already 'charged'."""
    src = STRIPE_CONNECT.read_text()
    idx = src.index('elif event_type == "payment_intent.succeeded":')
    block = src[idx:idx + 2500]
    assert "t.status = 'charge_processing'" in block, (
        "the succeeded handler must scope to charge_processing rows only"
    )
    assert "status = 'charged'" in block


def test_failed_webhook_covers_an_ach_return():
    """An ACH return arrives while the parent sits in charge_processing.

    If that status isn't in the handler's filter, the return is silently
    dropped: the parent stays 'charge_processing' forever, the artist is
    never paid, and nobody is told.
    """
    src = STRIPE_CONNECT.read_text()
    idx = src.index('elif event_type == "payment_intent.payment_failed":')
    block = src[idx:idx + 1500]
    assert "charge_processing" in block


def test_ach_return_email_does_not_say_card_declined():
    """Wording matters here — it's a returned bank debit, not a decline."""
    src = STRIPE_CONNECT.read_text()
    assert "Bank payment returned" in src
    assert "The artist has not been paid" in src


# ── charge path ─────────────────────────────────────────────────────

def test_charge_path_does_not_transfer_while_processing():
    """The processing branch must bail out before _transfer_to_artists."""
    src = PAYOUT_SCHEDULER.read_text()
    idx = src.index('if _pi_state == "processing":')
    block = src[idx:src.index('if _pi_state != "charged":')]
    assert "_transfer_to_artists" not in block, (
        "the ACH-processing branch must not transfer to artists"
    )
    assert "continue" in block


def test_charge_path_rejects_unknown_intent_states():
    """requires_action and friends must take the failure path, not 'charged'."""
    src = PAYOUT_SCHEDULER.read_text()
    assert 'if _pi_state != "charged":' in src
    idx = src.index('if _pi_state != "charged":')
    assert "_handle_charge_failure" in src[idx:idx + 900]


# ── admin plumbing ──────────────────────────────────────────────────

def test_admin_get_and_put_both_know_the_ach_key():
    """The GET and PUT handlers keep separate `payment_keys` lists.

    Adding the key to only one is a silent failure: the toggle renders and
    appears to save, but the value is dropped on write (or never loads).
    """
    src = (Path(__file__).resolve().parents[1] / "backend" / "routes" / "admin.py").read_text()
    get_idx = src.index('@router.get("/api/admin/payment-settings")')
    put_idx = src.index('@router.put("/api/admin/payment-settings")')
    get_block = src[get_idx:put_idx]
    put_block = src[put_idx:put_idx + 3000]
    assert "'ach_payments_enabled'" in get_block, "GET payment_keys missing the ACH key"
    assert "'ach_payments_enabled'" in put_block, "PUT payment_keys missing the ACH key"


def test_setup_intent_falls_back_to_card_only_on_error():
    """Naming us_bank_account on a Stripe account without ACH raises, and
    that must not take card setup down with it."""
    src = STRIPE_CONNECT.read_text()
    idx = src.index("pm_types = ach.payment_method_types(db)")
    block = src[idx:idx + 1400]
    assert 'pm_types = ["card"]' in block
    assert "SetupIntent.create" in block


# ── microdeposit fallback ───────────────────────────────────────────

def test_pending_bank_is_not_saved_as_the_active_payment_method():
    """A bank awaiting microdeposits CANNOT be charged.

    If the frontend saved it via /save-payment-method the venue would look
    ready to book while every charge failed. The microdeposit branch must
    bail out before that call.
    """
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    start = js.index("verify_with_microdeposits")
    end = js.index("var pmId = collected.setupIntent.payment_method")
    block = js[start:end]
    assert "save-payment-method" not in block, (
        "microdeposit branch must not save the unusable payment method"
    )
    assert "ach-pending-verification" in block
    assert "return;" in block


def test_pending_verification_columns_exist_in_both_schema_and_orm():
    """CLAUDE.md: db.py and models.py are kept in sync by hand."""
    db_py = (Path(__file__).resolve().parents[1] / "backend" / "db.py").read_text()
    models_py = (Path(__file__).resolve().parents[1] / "backend" / "models.py").read_text()
    for col in ("ach_pending_setup_intent_id", "ach_pending_verification_url",
                "ach_pending_bank_last4"):
        assert col in db_py, f"{col} missing from db.py"
        assert col in models_py, f"{col} missing from models.py ORM mirror"


def test_setup_intent_succeeded_webhook_clears_the_pending_state():
    """Promoting a verified bank must also clear the pending markers,
    otherwise the admin panel reports it as stuck forever."""
    src = STRIPE_CONNECT.read_text()
    idx = src.index('elif event_type == "setup_intent.succeeded":')
    block = src[idx:idx + 3500]
    assert "ach_pending_setup_intent_id = NULL" in block
    assert "stripe_payment_method_id = ?" in block


def test_billing_identity_is_resolved_server_side():
    """`venues` has no email column — a venue's contact address lives on the
    owning user. Reading it from /api/venues/{id} in the browser always came
    back empty and blocked every venue at the guard."""
    src = STRIPE_CONNECT.read_text()
    assert '"billing_email": billing_email' in src
    assert "get_all_entity_users" in src
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    assert "venueGetBillingIdentity" not in js, "dead client-side lookup still present"
    assert "setup.billing_email" in js


def test_venues_table_really_has_no_email_column(db):
    """Pins the fact above, so the client-side lookup isn't reintroduced."""
    cols = [r[1] for r in db.execute(text("PRAGMA table_info(venues)")).fetchall()]
    assert "email" not in cols


# ── admin visibility ────────────────────────────────────────────────

def test_ach_in_flight_route_precedes_the_txn_id_route():
    """FastAPI matches in declaration order: if /{txn_id} came first it
    would swallow 'ach-in-flight' and try to parse it as an integer."""
    src = (Path(__file__).resolve().parents[1] / "backend" / "routes"
           / "admin_payments.py").read_text()
    assert (src.index('"/api/admin/payments/ach-in-flight"')
            < src.index('"/api/admin/payments/{txn_id}"'))


def test_ach_in_flight_reports_held_payouts_and_staleness(db, seed_entities):
    """The numbers an admin actually acts on: how much artist money is held,
    and which charges are past the normal settlement window."""
    from backend.routes.admin_payments import ach_in_flight
    from datetime import datetime, timedelta

    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status)
                       VALUES (500, 20, '2026-09-01', 200, 'completed')"""))
    old = (datetime.utcnow() - timedelta(days=12)).isoformat()
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, from_user_id, to_user_id, amount_cents,
                                  venue_charge_cents, artist_payout_cents,
                                  commission_cents, status, transaction_type,
                                  created_at, stripe_payment_intent_id)
        VALUES (900, 500, 2, 1, 20000, 22000, 0, 2000, 'charge_processing',
                'venue_charge', :c, 'pi_test')
    """), {"c": old})
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, from_user_id, to_user_id, artist_id,
                                  amount_cents, artist_payout_cents, venue_charge_cents,
                                  commission_cents, status, transaction_type,
                                  parent_transaction_id)
        VALUES (901, 500, 2, 1, 10, 20000, 19000, 0, 1000, 'scheduled',
                'artist_payout', 900)
    """))
    db.commit()

    class A: id = 1; is_admin = 'true'
    out = ach_in_flight(admin=A(), db=db)
    assert out["count"] == 1
    row = out["charges"][0]
    assert row["transaction_id"] == 900
    assert row["held_payouts"] == 1
    assert row["held_payout_cents"] == 19000
    assert row["stale"] is True, "a 12-day-old ACH charge should flag as overdue"
    assert out["stale_count"] == 1
    assert out["held_payout_cents"] == 19000


def test_ach_in_flight_is_empty_when_nothing_is_processing(db, seed_entities):
    from backend.routes.admin_payments import ach_in_flight
    class A: id = 1; is_admin = 'true'
    out = ach_in_flight(admin=A(), db=db)
    assert out == {"charges": [], "count": 0, "stale_count": 0, "total_cents": 0,
                   "held_payout_cents": 0, "pending_verification": []}


# ── payment method display ──────────────────────────────────────────

def test_payment_method_endpoint_describes_a_bank_account():
    """It used to read pm.card.* unconditionally.

    For a us_bank_account `pm.card` is None, so it raised AttributeError into
    a bare `except` and returned has_card=False — a venue who had just linked
    a bank saw the empty "add a payment method" form as though nothing had
    happened, while the charge path used the bank quite happily.
    """
    src = STRIPE_CONNECT.read_text()
    idx = src.index("def get_venue_payment_method")
    block = src[idx:idx + 3000]
    assert 'pm_type == "us_bank_account"' in block
    assert '"bank_name"' in block
    # The card branch must be guarded rather than assumed.
    assert 'pm_type == "card" and getattr(pm, "card", None)' in block


def test_payment_method_endpoint_does_not_hide_unknown_types():
    """An unrendered type must still report that a method exists — claiming
    otherwise would prompt the venue to add a second one."""
    src = STRIPE_CONNECT.read_text()
    idx = src.index("def get_venue_payment_method")
    # To the next route, not a fixed 3,000 characters: a docstring added to
    # this endpoint (2026-11-18, when it gained its access check) pushed the
    # branch past that window and failed a test about a different thing.
    block = src[idx:src.index("\n@router.", idx)]
    tail = block[block.index("unrendered payment method type"):]
    assert '"has_card": True' in tail


def test_saved_method_stays_visible_and_both_rails_are_offered():
    """The UI contract the rewrite is built on."""
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    for el in ("venuePmChoice", "venueCardPane",
               "venueBankPane", "venueAchPending"):
        assert f'id="{el}"' in html, f"{el} missing from the payment section"
    # The old always-expanded card form + buried bank divider is gone.
    assert 'id="venueAchSection"' not in html


def test_card_element_is_only_mounted_into_a_visible_pane():
    """Mounting Stripe's Element into a hidden container yields a
    zero-height iframe the venue can't type into."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    # Mounting now lives in venueShowPaneMode, which only runs it on the
    # 'form' path — the 'current' summary hides the form entirely.
    idx = js.index("function venueShowPaneMode")
    block = js[idx:idx + 1200]
    assert "initVenueStripeCard()" in block
    assert "which === 'card'" in block


def test_stripe_config_error_cannot_wipe_the_bank_option():
    """initVenueStripeCard writes error HTML into its container. Pointed at
    the whole chooser it would delete the bank rail too."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    idx = js.index("async function initVenueStripeCard")
    block = js[idx:idx + 600]
    assert "getElementById('venueCardPane')" in block


def test_payment_method_is_chosen_from_a_select():
    """Was two buttons where the active one was styled differently. A select
    states the current choice outright, which is what that styling was
    straining to convey."""
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    assert 'id="venuePmChoice"' in html
    assert 'id="venuePmChoiceBank"' in html
    # The button-era ids are gone from both sides.
    assert "venuePickCardBtn" not in html
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    assert "venueSetPickActive" not in js
    assert "venuePickCardBtn" not in js


def test_bank_option_is_hidden_until_ach_is_enabled():
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    i = html.index('id="venuePmChoiceBank"')
    assert "hidden" in html[i:i + 80], "bank option must start hidden"
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    assert "opt.hidden = false" in js


def test_changing_payment_method_never_deletes_the_existing_one():
    """"Change" must be display-only. Wiping the stored method before a new
    one is saved would leave the venue unable to book, and bookings already
    scheduled would fail to charge."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    start = js.index("function venueUpdateCard")
    block = js[start:js.index("\n}", start)]
    assert "DELETE" not in block, "venueUpdateCard must not delete the saved method"
    assert "save-payment-method" not in block
    assert "payment-method'" not in block.replace("save-payment-method", "")

    # The only DELETE is behind the explicit Remove button.
    assert js.count("method: 'DELETE'") == 1
    di = js.index("method: 'DELETE'")
    assert "venueRemoveCard" in js[max(0, di - 900):di]


def test_cancelling_a_change_restores_the_saved_method():
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    start = js.index("window.venueCancelChange")
    assert "loadVenueCard()" in js[start:start + 200]


def test_cancel_uses_the_shared_button_class_and_sits_at_the_foot():
    """Solid-red `btn danger-solid` rather than inline colours, and placed
    below the panes so it reads as "back out of this section"."""
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    i = html.index('id="venueCancelChangeBtn"')
    btn = html[i:i + 200]
    # Matches the Create Gig modal's Close button: neutral with a border at
    # rest, highlighting on hover. Plain `.btn.ghost` is borderless outside a
    # modal, which is why this needs its own class.
    assert 'class="btn ghost-outline"' in btn
    assert "#ef4444" not in btn, "colours belong in the stylesheet, not inline"
    # Below both panes, not up in the select row.
    assert html.index('id="venueBankPane"') < html.index('id="venueCancelChangeRow"')
    assert html.index('id="venuePmChoice"') < html.index('id="venueCancelChangeRow"')


def test_method_select_sizes_to_its_content():
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    i = html.index('id="venuePmChoice"')
    block = html[i:i + 400]
    assert "min-width" not in block, "select should size to its longest option"


def test_changing_payment_method_can_be_cancelled(): 
    """"Change" hid the saved method with no way back short of a reload."""
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    assert 'id="venueCancelChangeBtn"' in html
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    assert "window.venueCancelChange" in js
    # Shown when changing an existing method...
    idx = js.index("function venueUpdateCard")
    assert "venueCancelChangeRow" in js[idx:idx + 900]
    # ...and hidden on first-time setup, where there's nothing to cancel to.
    idx2 = js.index("Choose how you'd like to pay")
    assert "cancelRow.style.display = 'none'" in js[idx2:idx2 + 300]


def test_picking_the_current_method_shows_it_instead_of_a_blank_form():
    """Selecting the rail you're already on is a no-op.

    Showing the empty setup form there invites a venue to re-enter a card
    they already gave us and end up with the same one saved twice over.
    Show what's on file and make them ask for the form explicitly.
    """
    html = (Path(__file__).resolve().parents[1] / "app" / "venue-create-gigs.html").read_text()
    for el in ("venueCardPaneCurrent", "venueCardPaneForm",
               "venueBankPaneCurrent", "venueBankPaneForm",
               "venueCardCurrentLabel", "venueBankCurrentLabel"):
        assert f'id="{el}"' in html, f"{el} missing"
    assert "Use a Different Card" in html
    assert "Use a Different Bank Account" in html

    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    idx = js.index("window.venuePickMethod")
    block = js[idx:idx + 900]
    assert "venueSavedMethod.type === which" in block
    assert "'current'" in block and "'form'" in block
    assert "window.venueProceedChange" in js


def test_saved_method_is_tracked_for_both_rails():
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    assert "var venueSavedMethod" in js
    # Declaration + a card branch + a bank branch + the cleared case. The
    # clear matters: a removed method would otherwise keep suppressing the
    # setup form.
    assert js.count("venueSavedMethod = {") == 4
    assert js.count("venueSavedMethod = { type: null, label: '' }") == 2


def test_card_element_only_mounts_when_the_form_is_actually_shown():
    """The 'current method' summary hides the form; mounting Stripe's Element
    behind it would give a zero-height iframe."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    idx = js.index("function venueShowPaneMode")
    block = js[idx:idx + 1200]
    cur_branch = block[block.index("if (mode === 'current')"):block.index("return;")]
    assert "initVenueStripeCard" not in cur_branch, (
        "must not mount the card Element while the form is hidden"
    )
    assert "initVenueStripeCard()" in block


def test_solid_danger_button_is_a_shared_class_not_inline_styles():
    """`.btn.danger` is transparent-with-red-border, so the filled-red look
    was being pasted inline each time it was wanted. It's a class now.

    It lives in gigsfill.css rather than gigsfill-modern.css because the
    former is loaded by far more pages — defining it in the narrower sheet
    would have made it silently do nothing on most of the site.
    """
    root = Path(__file__).resolve().parents[1]
    css = (root / "app" / "static" / "css" / "gigsfill.css").read_text()
    assert ".btn.danger-solid" in css
    assert ".btn.ghost-outline" in css
    assert "#ef4444" in css

    html = (root / "app" / "venue-create-gigs.html").read_text()
    # The page must actually load the sheet that defines it.
    assert "css/gigsfill.css" in html
    # Both buttons use the class; neither re-pastes the colours inline.
    # Remove keeps the solid-red treatment; Cancel is not destructive.
    assert html.count('class="btn danger-solid"') == 1
    assert "background:#ef4444;border:1px solid #ef4444" not in html


def test_admin_panel_surfaces_a_venue_stranded_awaiting_microdeposits(db, seed_entities):
    """This is the safety net for the untested microdeposit path.

    2026-09-29: testing the browser flow end to end was deliberately deferred
    (it needs a production Stripe key swap, which carries more risk than the
    bug it would catch). The fallback is that an admin can SEE a venue stuck
    awaiting verification and help them manually — so that listing has to
    actually work.
    """
    from backend.routes.admin_payments import ach_in_flight

    db.execute(text("""
        INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_customer_id,
             ach_pending_setup_intent_id, ach_pending_verification_url,
             ach_pending_bank_last4)
        VALUES ('venue', 20, 'cus_test', 'seti_test123',
                'https://stripe.com/verify/abc', '6789')
    """))
    db.commit()

    class A: id = 1; is_admin = 'true'
    out = ach_in_flight(admin=A(), db=db)

    pending = out["pending_verification"]
    assert len(pending) == 1, "a stranded venue must appear in the admin listing"
    row = pending[0]
    assert row["venue_id"] == 20
    assert row["venue_name"] == "Bobs Bar", "admin needs the name, not just an id"
    assert row["bank_last4"] == "6789"
    # The verification URL is what lets an admin help the venue finish.
    assert row["verification_url"] == "https://stripe.com/verify/abc"


def test_a_verified_venue_drops_off_the_stranded_list(db, seed_entities):
    """The webhook clears the pending markers; if it didn't, a venue that had
    finished verifying would sit on the admin list forever."""
    from backend.routes.admin_payments import ach_in_flight

    db.execute(text("""
        INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_payment_method_id,
             ach_pending_setup_intent_id)
        VALUES ('venue', 20, 'pm_verified', NULL)
    """))
    db.commit()

    class A: id = 1; is_admin = 'true'
    assert ach_in_flight(admin=A(), db=db)["pending_verification"] == []


def test_microdeposit_copy_does_not_assert_a_deposit_count():
    """Stripe has two microdeposit variants and we don't know which applies.

    `next_action.verify_with_microdeposits.microdeposit_type` is either
    `amounts` (two deposits whose values the venue enters) or
    `descriptor_code` (one $0.01 deposit carrying a 6-character code in the
    statement description). `descriptor_code` is Stripe's modern default.

    Copy that promises "two small deposits" sends a venue hunting for the
    wrong thing on their bank statement, so we state no count and defer to
    Stripe's hosted page, which is authoritative.
    """
    root = Path(__file__).resolve().parents[1]
    targets = [
        root / "app" / "venue-create-gigs.html",
        root / "app" / "static" / "js" / "venue-stripe-payment.js",
        root / "app" / "static" / "js" / "admin-payments.js",
    ]
    banned = ["two small deposits", "two test deposits", "two small amounts",
              "Confirm the amounts", "confirm the amounts",
              "enter the amounts", "both amounts"]
    for path in targets:
        text = path.read_text()
        for phrase in banned:
            assert phrase not in text, (
                f"{path.name} asserts a microdeposit count/action we can't know: {phrase!r}"
            )


def test_microdeposit_flow_points_the_venue_at_stripes_own_page():
    """We deliberately don't build an amount-entry form — Stripe hosts one,
    and it words the instructions correctly for whichever variant applies."""
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "js"
          / "venue-stripe-payment.js").read_text()
    assert "hosted_verification_url" in js
    src = STRIPE_CONNECT.read_text()
    assert "hosted_verification_url" in src


# ══════════════════════════════════════════════════════════════════════
# The charge side had never allowed the rail the setup side offered
# (2026-11-20)
#
# From production: *"venue demo is using bank account, not credit card ...
# The PaymentMethod provided (us_bank_account) is not allowed for this
# PaymentIntent."*
#
# `ach.payment_method_types()` existed, was documented as "to offer a
# venue on a SetupIntent", and was called from exactly one place -- the
# SetupIntent. All FIVE `PaymentIntent.create` calls passed nothing, and
# Stripe defaults that to `["card"]`.
#
# So the platform let a venue attach a bank account and then refused to
# charge it, by every path. Everything downstream of the charge -- the
# `charge_processing` hold, the settlement webhook, the payout gate --
# had been built and tested; the charge itself had never been reached
# with a bank account, which is why a real venue found it.
# ══════════════════════════════════════════════════════════════════════

import ast as _ast

BACKEND = Path(__file__).resolve().parents[1] / "backend"


def _payment_intent_creates():
    """Every `*.PaymentIntent.create(...)` call in the backend.

    Yields (path, lineno, set-of-keyword-names).
    """
    for path in sorted(BACKEND.rglob("*.py")):
        try:
            tree = _ast.parse(path.read_text())
        except SyntaxError:                      # pragma: no cover
            continue
        for node in _ast.walk(tree):
            if not isinstance(node, _ast.Call):
                continue
            f = node.func
            if not (isinstance(f, _ast.Attribute) and f.attr == "create"):
                continue
            if not (isinstance(f.value, _ast.Attribute)
                    and f.value.attr == "PaymentIntent"):
                continue
            kw = {k.arg for k in node.keywords if k.arg}
            yield path, node.lineno, kw


def test_every_payment_intent_allows_the_venues_rails():
    """The test that would have caught this, and the one that keeps a
    sixth call site from shipping with the same hole.

    Omitting `payment_method_types` is not a neutral default -- Stripe
    reads it as card-only, so the failure is invisible until a venue
    without a card tries to pay.
    """
    sites = list(_payment_intent_creates())
    assert len(sites) >= 5, (
        f"expected at least the five known charge sites, found {len(sites)}")
    offenders = [f"{p.relative_to(BACKEND.parent)}:{ln}"
                 for p, ln, kw in sites
                 if "payment_method_types" not in kw
                 and "automatic_payment_methods" not in kw]
    assert not offenders, (
        "these PaymentIntents default to CARD-ONLY, so a venue paying by "
        "bank is refused with 'The PaymentMethod provided "
        "(us_bank_account) is not allowed for this PaymentIntent':\n  "
        + "\n  ".join(offenders)
        + "\n\nPass `payment_method_types=ach.payment_method_types(<db>)`.")


def test_every_payment_intent_takes_the_list_from_the_one_helper():
    """Not a hand-written `["card", "us_bank_account"]` at each site.

    Five copies of a payment-rail list is the Styles-list bug with money
    attached: the setup side and the charge side disagreeing is exactly
    what produced this outage, and they can only agree if there is one
    list.
    """
    bad = []
    for path, ln, _ in _payment_intent_creates():
        tree = _ast.parse(path.read_text())
        for node in _ast.walk(tree):
            if not (isinstance(node, _ast.Call) and node.lineno == ln):
                continue
            for k in node.keywords:
                if k.arg != "payment_method_types":
                    continue
                # Must be a call, not a literal list.
                if not isinstance(k.value, _ast.Call):
                    bad.append(f"{path.relative_to(BACKEND.parent)}:{ln} "
                               f"hard-codes the list")
                elif getattr(k.value.func, "attr", "") != "payment_method_types":
                    bad.append(f"{path.relative_to(BACKEND.parent)}:{ln} "
                               f"calls something else")
    assert not bad, "\n  ".join(bad)


def test_the_helper_serves_setup_and_charge():
    """It is used on both ends now. A helper named for one end and used
    only there is how the two drifted for as long as they did."""
    src = (BACKEND / "services" / "ach.py").read_text()
    fn = src[src.index("def payment_method_types("):]
    fn = fn[:fn.index("\n\n\n")] if "\n\n\n" in fn else fn
    assert "SetupIntent" in fn and "PaymentIntent" in fn, (
        "the docstring must name both ends, or the next person uses it for "
        "one of them again")


# ── our failures must not count as the venue's ────────────────────────

def test_a_platform_error_is_not_a_venue_strike():
    """`charge_attempts` reaching MAX suspends the venue and tells its
    artists the payment bounced, so only a failure the venue can FIX
    belongs in it.

    The ACH bug above landed in the generic `except Exception`, which
    calls `_handle_charge_failure` -- so it bumped the venue's counter and
    was two nightly retries from suspending a venue over a configuration
    mistake on this side.
    """
    src = (BACKEND / "payout_scheduler.py").read_text()
    tree = _ast.parse(src)
    fn = next(f for f in _ast.walk(tree)
              if isinstance(f, _ast.FunctionDef)
              and f.name == "process_payouts_now")

    platform = None
    generic = None
    for h in _ast.walk(fn):
        if not isinstance(h, _ast.ExceptHandler):
            continue
        names = _ast.dump(h.type) if h.type else ""
        if "InvalidRequestError" in names:
            platform = h
        elif h.type is not None and "Exception" in names and "stripe" not in names:
            generic = h

    assert platform is not None, (
        "no handler for stripe.error.InvalidRequestError -- a payment "
        "method type we failed to allow, a bad parameter or a revoked key "
        "would be charged against the venue")
    for name in ("AuthenticationError", "PermissionError"):
        assert name in _ast.dump(platform.type), (
            f"{name} is also ours, not the venue's")

    body = _ast.dump(platform)
    assert "_handle_charge_failure" not in body, (
        "the platform handler calls _handle_charge_failure, which bumps "
        "charge_attempts and walks the venue toward suspension")
    assert "platform_error_attempts" in body, (
        "a platform error must still be recorded somewhere")
    assert "_send_admin_alert" in body, (
        "the operator is the only one who can fix a platform error, so the "
        "operator has to be told -- otherwise it retries silently forever")

    # Ordering: a bare `except Exception` above it would swallow these.
    assert generic is not None
    assert platform.lineno < generic.lineno, (
        "the platform handler sits below the generic `except Exception`, "
        "which catches first -- so it never runs")


def test_a_card_decline_is_still_the_venues(ate=None):
    """The other direction, which matters just as much: a real decline
    must still count, or nothing ever suspends a venue whose card is
    dead."""
    src = (BACKEND / "payout_scheduler.py").read_text()
    tree = _ast.parse(src)
    fn = next(f for f in _ast.walk(tree)
              if isinstance(f, _ast.FunctionDef)
              and f.name == "process_payouts_now")
    card = next(h for h in _ast.walk(fn)
                if isinstance(h, _ast.ExceptHandler) and h.type is not None
                and "CardError" in _ast.dump(h.type))
    assert "_handle_charge_failure" in _ast.dump(card), (
        "a card decline no longer counts against the venue, so a dead card "
        "never leads to suspension")


def test_the_idempotency_key_moves_on_a_platform_error():
    """Stripe caches a failed response under an idempotency key for 24h
    (this module's own Refire note says so). A platform error deliberately
    does not bump `attempts`, so without a second dimension the retry
    after the fix replays the cached error and the fix looks broken."""
    src = (BACKEND / "payout_scheduler.py").read_text()
    # Built above the call rather than inline -- see the comment there:
    # a parenthesised value inside the call confuses
    # test_statement_descriptor.py's regex into reporting a missing
    # statement descriptor.
    i = src.index("_idem_key = (")
    key = src[i:src.index("\n\n", i)]
    assert "_platform_errs" in key and "_pe" in key, (
        f"the key has no platform-error dimension: {key}")
    assert "attempts + 1" in key, (
        "the key lost the venue-attempt dimension, so an ordinary retry "
        "would replay Stripe's cached decline")
    assert "idempotency_key=_idem_key" in src, "the key is not passed"
