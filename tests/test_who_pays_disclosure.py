"""Who pays the artist, said the same way everywhere it is shown.

2026-11-13, the owner: *"on artist and venue pages, do the gig details
specify who is paying the artist? ... maybe on all gig details popups,
the artist and venue always see who is paying... add a line 'Who Pays Gig
Fee?', then a line of text saying either of the two options."*

The answer to the first question was **mostly no, and where it did say
something it said the wrong thing**:

  * `venue_pays_direct` was computed in one query and rendered by nothing;
  * a SELF-PAY gig was labelled **"Free Trial Venue"** in the gig modal
    and in four emails, because `payments_suspended` is set by both and
    nothing checked `billing_mode`. Right instruction, wrong label — and
    on the venue side materially wrong, since "your card will not be
    charged" omitted the booking fee that was accruing.

The label says "the artist", at the owner's choice, not "gig fee": in
this codebase "gig fee" has meant both the platform fee and the artist's
pay, and that ambiguity is what printed "a GigsFill service fee of 100%"
on every venue's Payments tab.
"""
import pytest
from sqlalchemy import text

from backend.services import billing_mode as bm


@pytest.fixture
def gig(db, seed_entities):
    db.execute(text("UPDATE venues SET timezone = 'America/New_York' WHERE id = 20"))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status)
        VALUES (500, 20, '2099-06-01', '20:00', '23:00', 300, 'booked')"""))
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, status)
        VALUES (500, 1, '20:00', '23:00', 300, 'booked')"""))
    db.commit()
    return 500


def self_pay(db, venue_id=20):
    db.execute(text(
        "INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
        "VALUES (:v, 1, 'self_pay')"), {"v": venue_id})
    bm.record_change(db, venue_id, "self_pay", source="admin")
    db.commit()


def free_trial(db, venue_id=20):
    db.execute(text(
        "INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
        "VALUES (:v, 1)"), {"v": venue_id})
    db.commit()


# ── the three arrangements ────────────────────────────────────────────────

def test_full_service_tells_each_side_what_happens(db, gig):
    d = bm.disclosure(db, gig)
    assert d["mode"] == "full_service"
    assert "GigsFill" in d["artist"]
    assert "Don't pay them on the night" in d["venue"]


def test_self_pay_says_the_venue_pays_and_names_it(db, gig):
    self_pay(db)
    d = bm.disclosure(db, gig, venue_name="Bobs Bar")
    assert d["mode"] == "self_pay"
    assert "Bobs Bar pays you directly" in d["artist"]
    assert "not processing this payment" in d["artist"]
    assert d["venue"].startswith("You do")


def test_a_free_trial_is_not_called_self_pay(db, gig):
    free_trial(db)
    d = bm.disclosure(db, gig, venue_name="Bobs Bar")
    assert d["mode"] == "free_trial"
    assert "free trial" in d["venue"].lower()


def test_the_label_is_about_the_artist_not_the_fee():
    assert bm.LABEL == "Who pays the artist"
    assert "fee" not in bm.LABEL.lower()


# ── tense ─────────────────────────────────────────────────────────────────

def test_an_upcoming_gig_says_what_will_happen(db, gig):
    d = bm.disclosure(db, gig)
    assert d["settled"] is False
    assert "payout is sent" in d["artist"]


def test_a_finished_gig_says_what_did_happen(db, gig):
    db.execute(text("UPDATE gigs SET date = '2020-01-01' WHERE id = 500"))
    db.execute(text("UPDATE gig_slots SET start_time='20:00', end_time='23:00' "
                    "WHERE gig_id = 500"))
    db.commit()
    d = bm.disclosure(db, gig)
    assert d["settled"] is True
    assert "paid you" in d["artist"]


def test_only_the_venue_can_change_it_and_only_before_the_gig(db, gig):
    assert bm.disclosure(db, gig)["venue_can_change"] is True
    free_trial(db)
    assert bm.disclosure(db, gig)["venue_can_change"] is False, "not on a free trial"


# ── the surfaces ──────────────────────────────────────────────────────────

def test_the_email_vars_set_exactly_one_mode_flag(db, gig):
    for setup, flag in ((lambda: None, "pays_is_full_service"),
                        (lambda: self_pay(db), "pays_is_self_pay")):
        db.execute(text("DELETE FROM venue_payment_overrides"))
        db.execute(text("DELETE FROM venue_billing_mode_history"))
        db.commit()
        setup()
        v = bm.disclosure_vars(db, gig, 20, "Bobs Bar")
        on = [k for k in v if k.startswith("pays_is_") and v[k]]
        assert on == [flag], (flag, on)


def test_the_four_booking_emails_carry_the_line():
    from backend.email_templates import TEMPLATES
    for key, var in (("artist_gig_booked", "pays_artist"),
                     ("artist_gig_cancelled", "pays_artist"),
                     ("venue_gig_booked", "pays_venue"),
                     ("venue_gig_cancelled", "pays_venue")):
        body = TEMPLATES[key]["body"]
        assert "{{pays_label}}" in body, key
        assert "{{" + var + "}}" in body, key


def test_the_email_block_disappears_when_there_is_nothing_to_say():
    """Wrapped in {{#pays_artist}} so a send that could not build the vars
    renders no empty bordered box."""
    from backend.email_templates import TEMPLATES
    from backend.scheduler import render_template
    body = TEMPLATES["artist_gig_booked"]["body"]
    assert "Who pays" not in render_template(body, {})


def test_the_email_block_renders_the_sentence(db, gig):
    from backend.email_templates import TEMPLATES
    from backend.scheduler import render_template
    self_pay(db)
    out = render_template(TEMPLATES["artist_gig_booked"]["body"],
                          bm.disclosure_vars(db, gig, 20, "Bobs Bar"))
    assert "Who pays the artist" in out
    assert "Bobs Bar pays you directly" in out


def test_the_gig_modal_sends_the_whole_block():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/routes/gig_modal.py").read_text()
    assert '"pays": _pays,' in src
    assert "_bm.is_free_trial(db, gig[\"venue_id\"])" in src


def test_the_modal_renders_it_for_both_sides():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1]
          / "app/static/js/gig-modal.js").read_text()
    assert "_isVenueView ? _p.venue : _p.artist" in js


def test_free_trial_now_means_free_trial_in_the_mail_helper():
    """The one-line cause of the mislabel."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/services/email_dispatch.py").read_text()
    fn = src[src.index("def _venue_on_free_trial"):]
    fn = fn[:fn.index("\ndef ")]
    assert "billing_mode" in fn
    assert "!= \"self_pay\"" in fn


# ── the contract ──────────────────────────────────────────────────────────
#
# 2026-11-13. Section 5 said, for every engagement:
#
#     "Payment shall be made on the date of performance unless otherwise
#      agreed upon in writing by both parties."
#
# which is FALSE on full service -- the venue's card is charged after the
# gig and the artist is paid the following day. That is the majority case,
# and it is the one sentence an artist would point at in a dispute about
# when they should have been paid.


def test_full_service_contract_does_not_promise_payment_on_the_night():
    clause = bm.contract_payment_clause(bm.FULL_SERVICE)
    assert "day after the performance" in clause
    assert "on the date of performance" not in clause


def test_self_pay_contract_says_the_venue_pays_on_the_night():
    clause = bm.contract_payment_clause(bm.SELF_PAY)
    assert "directly to Performer on the date of performance" in clause
    assert "does not collect or process payment" in clause


def test_the_contract_speaks_in_the_third_person():
    """A signed document says what the parties agree, not what "you" do."""
    for mode in (bm.FULL_SERVICE, bm.SELF_PAY, bm.FREE_TRIAL):
        clause = bm.contract_payment_clause(mode)
        assert " you " not in " " + clause.lower() + " ", mode
        assert "Performer" in clause and "Venue" in clause or "GigsFill" in clause


def test_the_clause_falls_back_to_full_service_not_to_silence(db):
    """Wrong in the safe direction: it promises the artist a payout
    GigsFill would in fact make."""
    assert bm.contract_clause_for_gig(db, 99999) == \
        bm.contract_payment_clause(bm.FULL_SERVICE)


def test_a_real_gig_gets_its_own_arrangement(db, gig):
    self_pay(db)
    assert "directly to Performer" in bm.contract_clause_for_gig(db, gig, 20)


def test_a_preview_uses_the_venues_current_arrangement(db, seed_entities):
    assert "through GigsFill" in bm.contract_clause_for_venue(db, 20)
    self_pay(db)
    assert "directly to Performer" in bm.contract_clause_for_venue(db, 20)


def test_the_old_blanket_sentence_is_gone_from_both_contract_builders():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/routes/contracts.py").read_text()
    assert "Payment shall be made on the date of performance unless" not in src
    assert "contract_clause_for_gig" in src
    assert "contract_clause_for_venue" in src
