"""A venue recovers its PRO license fees from artist pay, and says so.

2026-12-23, the owner: *"some venues take these fees out of their artist
pay! We need to implement this."* And on the follow-up: *"split the acts"*
-- the license covers the NIGHT, so a three-act bill carries a third each.

WHAT THIS FILE IS DEFENDING. Three things, in the order they would hurt.

1. The money. The deduction reduces the act's pay and nothing else, which
   makes it equivalent to the venue having posted a lower figure -- so the
   platform fee, the venue's charge, the payout and the 1099 are coherent
   with no second money path. A test here that only checks the helper would
   miss the one thing that matters, which is whether the TRANSACTION
   carries the net.

2. The disclosure. A deduction the act discovers on its payout would be
   indefensible, so it has to appear before booking (the gig modal), in the
   booking email, in the signed agreement and on the Payments tab. Each of
   those is pinned at the SOURCE that produces it, not at the formatter --
   the `$0 should be TBD` lesson: three correct frontend fixes were inert
   because the feed could never send the value they branched on.

3. The guardrails. A TBD night has nothing to deduct from; a door deal's
   pay is not known until the receipts are; and a fixed share of a $20
   open-mic slot stops being a cost recovery. The last one is also
   MECHANICAL: a deduction that reached the whole pay would make
   `amount_cents` zero, and `_create_booking_transaction` returns early on a
   flat zero -- so the act would be booked with no payout row at all.
"""
import asyncio
import ast
import re

import pytest
from sqlalchemy import text

from backend.services import pro_license as pl


# ── helpers ───────────────────────────────────────────────────────────────

class _User:
    def __init__(self, uid):
        self.id = uid


def _recovering(db, venue_id=20, per_show_cents=1400, pct=50, shows=100,
                fees=(("ASCAP", 80000), ("BMI", 60000)), enabled=True):
    """Put `venue_id` on license recovery, the way the panel would.

    `include_in_recovery` is set on every row here, because since
    2026-12-23 that is what "recovering against this license" means --
    the venue ticks Recover on the ones artists help carry and leaves it
    off for a cost of doing business. A fixture that skipped it would
    stage a venue recovering against NOTHING, and every arithmetic
    assertion downstream would be about zero."""
    for name, cents in fees:
        db.execute(text(
            "INSERT INTO pro_licenses (venue_id, pro_name, annual_fee_cents, "
            "                          include_in_recovery) "
            "VALUES (:v, :p, :c, 1)"), {"v": venue_id, "p": name, "c": cents})
    db.execute(text(
        "UPDATE venues SET pro_recover_from_artist = :en, pro_recover_pct = :p, "
        "pro_expected_shows = :s, pro_per_show_cents = :c WHERE id = :v"),
        {"en": 1 if enabled else 0, "p": pct, "s": shows,
         "c": per_show_cents, "v": venue_id})
    db.commit()


def _gig(db, gig_id=300, venue_id=20, pay=200.00, slots=1, slot_pay=None,
         artist_id=None):
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time, "
        "pay, status) VALUES (:g, :v, :a, '2027-03-01', '20:00', '23:00', "
        ":p, 'open')"),
        {"g": gig_id, "v": venue_id, "a": artist_id, "p": pay})
    for n in range(1, slots + 1):
        db.execute(text(
            "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, "
            "pay, status) VALUES (:g, :n, '20:00', '23:00', :p, 'open')"),
            {"g": gig_id, "n": n, "p": slot_pay if slot_pay is not None else pay})
    db.commit()
    return gig_id


# ── 1. the arithmetic ─────────────────────────────────────────────────────

def test_the_calculator_divides_the_year_and_rounds_down():
    """Annual fees x the venue's percentage / the shows it expects.

    Rounds DOWN, because over-recovering by a cent on every show for a year
    is the direction a venue would rather not be wrong in -- and because the
    browser mirrors this arithmetic, so the two have to agree exactly.
    """
    assert pl.suggested_per_show_cents(140000, 50, 100) == 700
    # 1400 * 50% = 700.00 over 99 shows = 7.0707..., floored.
    assert pl.suggested_per_show_cents(140000, 50, 99) == 707
    # Any missing input answers zero rather than guessing one.
    assert pl.suggested_per_show_cents(140000, 50, 0) == 0
    assert pl.suggested_per_show_cents(140000, 0, 100) == 0
    assert pl.suggested_per_show_cents(0, 50, 100) == 0
    assert pl.suggested_per_show_cents(None, None, None) == 0
    # A percentage out of range is clamped, never multiplied.
    assert pl.suggested_per_show_cents(140000, 500, 100) == 1400


def test_the_annual_total_sums_every_pro(db, seed_entities):
    """Four PROs means four fees. A room carrying ASCAP and BMI pays two
    licenses, and recovering against one of them under-recovers by half."""
    _recovering(db, fees=(("ASCAP", 80000), ("BMI", 60000), ("SESAC", 20000)))
    assert pl.annual_total_cents(db, 20) == 160000
    # A PRO with no fee entered is "not told", not zero-cost -- but it
    # contributes nothing to a sum either way.
    db.execute(text("INSERT INTO pro_licenses (venue_id, pro_name) "
                    "VALUES (20, 'GMR')"))
    db.commit()
    assert pl.annual_total_cents(db, 20) == 160000


def test_the_split_is_by_slot_count_not_by_who_has_booked(db, seed_entities):
    """THE reason the split is stable.

    Bookings arrive one at a time. Counting BOOKED acts would charge the
    first act the whole figure and then have to re-cut it when the second
    signed -- after the first act's contract had already stated a number.
    The slots are the venue's own statement of how many acts the night has,
    and they exist before anybody books.
    """
    _recovering(db, per_show_cents=900)
    gid = _gig(db, slots=3)
    assert pl.acts_on_night(db, gid) == 3
    assert pl.deduction_cents(db, gid, 20, 20000) == 300

    # One act books. The figure must not move.
    db.execute(text("UPDATE gig_slots SET artist_id = 10, status = 'booked' "
                    "WHERE gig_id = :g AND slot_number = 1"), {"g": gid})
    db.commit()
    assert pl.deduction_cents(db, gid, 20, 20000) == 300


def test_a_cancelled_slot_carries_nothing(db, seed_entities):
    """A cancelled slot is neither booked nor outstanding, the same rule the
    Line-Up card's slot strip uses -- so a three-slot night with one
    cancelled splits two ways, not three."""
    _recovering(db, per_show_cents=900)
    gid = _gig(db, slots=3)
    db.execute(text("UPDATE gig_slots SET status = 'cancelled' "
                    "WHERE gig_id = :g AND slot_number = 3"), {"g": gid})
    db.commit()
    assert pl.acts_on_night(db, gid) == 2
    assert pl.deduction_cents(db, gid, 20, 20000) == 450


def test_a_legacy_gig_with_no_slot_rows_is_one_act(db, seed_entities):
    """A single-slot gig keeps its act on `gigs.artist_id` and may have NO
    `gig_slots` rows at all. Answering 0 there would divide by nothing."""
    _recovering(db, per_show_cents=700)
    gid = _gig(db, slots=0)
    assert pl.acts_on_night(db, gid) == 1
    assert pl.deduction_cents(db, gid, 20, 20000) == 700


# ── 2. the guardrails ─────────────────────────────────────────────────────

def test_a_tbd_night_is_never_deducted_from(db, seed_entities):
    """`gigs.pay` NULL means nobody has priced the night.

    `_create_booking_transaction` writes no row at all for a flat zero and
    the venue settles with the act directly after the show, so there is
    nothing on this side to subtract from -- and promising a deduction
    against a figure neither side has agreed is a sentence nobody can act
    on.
    """
    _recovering(db)
    gid = _gig(db, pay=None, slot_pay=None)
    assert pl.deduction_cents(db, gid, 20, None) == 0
    assert pl.explain(db, gid, 20, None) is None


def test_a_zero_pay_night_is_never_deducted_from(db, seed_entities):
    """A charity night and a pure-door slot both book at zero. Neither has
    a fee to take a share of; a door slot's share lands at settlement."""
    _recovering(db)
    gid = _gig(db, pay=0)
    assert pl.deduction_cents(db, gid, 20, 0) == 0


def test_the_deduction_never_takes_more_than_a_quarter_of_a_slots_pay(db, seed_entities):
    """The guardrail, and it has two reasons.

    A $14 share of a $20 open-mic slot has stopped being a cost recovery.
    And mechanically: a deduction that reached the whole pay would make
    `amount_cents` zero, at which point `_create_booking_transaction`
    returns early and writes NO transaction -- so the act would be booked
    with no payout row at all.
    """
    _recovering(db, per_show_cents=1400)
    gid = _gig(db, pay=20.00)
    assert pl.deduction_cents(db, gid, 20, 2000) == 500
    # And the cap is a share of THIS slot, so a well-paid night takes the
    # venue's whole figure.
    big = _gig(db, gig_id=301, pay=400.00)
    assert pl.deduction_cents(db, big, 20, 40000) == 1400


def test_the_cap_leaves_a_payout_row_behind(db, seed_entities):
    """The mechanical half of the cap, asserted as the property it protects
    rather than as the constant: whatever the venue sets, the net pay stays
    above zero, so the booking still writes a transaction."""
    _recovering(db, per_show_cents=10_000_000)
    gid = _gig(db, pay=1.00)
    ded = pl.deduction_cents(db, gid, 20, 100)
    assert ded < 100, "a deduction that takes the whole fee writes no payout row"


def test_a_venue_that_has_not_switched_it_on_deducts_nothing(db, seed_entities):
    """BOTH halves are required. The checkbox alone recovers nothing and a
    figure alone is a calculation the venue has not switched on -- and a
    surface disclosing a deduction nobody is taking is worse than one
    disclosing none."""
    _recovering(db, per_show_cents=1400, enabled=False)
    gid = _gig(db)
    assert pl.per_show_cents(db, 20) == 0
    assert pl.deduction_cents(db, gid, 20, 20000) == 0

    db.execute(text("UPDATE venues SET pro_recover_from_artist = 1, "
                    "pro_per_show_cents = NULL WHERE id = 20"))
    db.commit()
    assert pl.per_show_cents(db, 20) == 0
    assert pl.settings(db, 20)["active"] is False


def test_every_lookup_falls_closed(db, seed_entities):
    """A failure means NO deduction -- the opposite of the blocking gates in
    this tree, which fall open.

    Which way each is wrong decides it: a missed deduction costs the venue a
    few dollars it can see on its own settings page, while a wrongly-applied
    one underpays a real musician and nobody finds out.
    """
    _recovering(db)
    gid = _gig(db)
    assert pl.deduction_cents(db, gid, 20, 20000) > 0
    db.execute(text("DROP TABLE pro_licenses"))
    db.commit()
    # `pro_licenses` is gone, so the annual total cannot be read. The stored
    # per-show figure survives that, deliberately -- it is the figure, not a
    # derivation of the fees -- so the test drops the real input instead.
    db.execute(text("UPDATE venues SET pro_per_show_cents = NULL WHERE id = 20"))
    db.commit()
    assert pl.deduction_cents(db, gid, 20, 20000) == 0
    assert pl.explain(db, gid, 20, 20000) is None


def test_an_unreadable_settings_row_deducts_nothing(db, seed_entities):
    """The hard version of falling closed: the settings query itself RAISES,
    which must not propagate into a booking.

    Staged by renaming the column out from under it rather than by dropping
    `venues`, which foreign keys refuse -- and a test that cannot stage the
    failure it names is a test that passes for the wrong reason.
    """
    _recovering(db)
    gid = _gig(db)
    db.execute(text("ALTER TABLE venues RENAME COLUMN pro_per_show_cents "
                    "TO pro_per_show_cents_gone"))
    db.commit()
    assert pl.deduction_cents(db, gid, 20, 20000) == 0
    assert pl.explain(db, gid, 20, 20000) is None
    assert pl.settings(db, 20)["active"] is False


# ── 3. the words ──────────────────────────────────────────────────────────

def test_nothing_to_say_returns_none_and_never_a_zero(db, seed_entities):
    """Every caller renders `None` as nothing. A "$0.00 licensing" line on a
    night with no deduction invents a charge."""
    gid = _gig(db)
    assert pl.explain(db, gid, 20, 20000) is None
    assert pl.contract_clause(0, 20000) == ""
    assert pl.email_vars(db, gid, 20, 20000)["pro_fee_applies"] == ""


def test_the_sentence_names_the_figure_the_gross_and_the_net(db, seed_entities):
    _recovering(db, per_show_cents=700)
    gid = _gig(db)
    e = pl.explain(db, gid, 20, 20000, venue_name="Bobs Bar")
    assert e["cents"] == 700
    assert e["gross_cents"] == 20000
    assert e["net_cents"] == 19300
    for part in ("$7.00", "$193.00", "$200.00", "Bobs Bar"):
        assert part in e["detail"], f"the explanation drops {part}"


def test_a_split_night_says_it_is_split(db, seed_entities):
    """A venue's figure divided three ways reads as a mistake unless the
    sentence says the license covers the night."""
    _recovering(db, per_show_cents=900)
    gid = _gig(db, slots=3)
    e = pl.explain(db, gid, 20, 20000)
    assert e["cents"] == 300
    assert "3 acts" in e["detail"]
    assert "$9.00" in e["detail"], "the sentence must name the whole night's figure"
    # One act: no split clause at all, because there is nothing to explain.
    solo = _gig(db, gig_id=302, slots=1)
    assert "acts on it" not in pl.explain(db, solo, 20, 20000)["detail"]


def test_a_capped_slot_says_why_it_is_lower(db, seed_entities):
    """Otherwise the act compares notes with the headliner and reads the
    difference as a mistake."""
    _recovering(db, per_show_cents=1400)
    gid = _gig(db, pay=20.00)
    e = pl.explain(db, gid, 20, 2000)
    assert e["capped"] is True
    assert "25%" in e["detail"]
    uncapped = pl.explain(db, _gig(db, gig_id=303, pay=400.00), 20, 40000)
    assert uncapped["capped"] is False
    assert "25%" not in uncapped["detail"]


def test_the_venue_reads_it_as_recovering_not_as_losing(db, seed_entities):
    _recovering(db, per_show_cents=700)
    gid = _gig(db)
    v = pl.explain(db, gid, 20, 20000, viewer="venue")["detail"]
    a = pl.explain(db, gid, 20, 20000, viewer="artist")["detail"]
    assert v != a
    assert "recovering" in v
    assert "$7.00" in v and "$193.00" in v


def test_the_contract_clause_is_third_person_and_names_the_net(db, seed_entities):
    """A signed document says what the parties agree, not what "you" do --
    the same rule `billing_mode.contract_payment_clause` follows."""
    c = pl.contract_clause(700, 20000, acts=1, venue_name="Bobs Bar")
    assert "$7.00" in c and "$193.00" in c
    assert "Performer" in c and "Bobs Bar" in c
    assert " you " not in c.lower(), "the contract must not address a reader"
    # And it says whose obligation the license remains.
    assert "responsibility" in c
    # A split night says so in the document too.
    assert "3 acts" in pl.contract_clause(300, 20000, acts=3, venue_name="Bobs Bar")


def test_the_email_flag_is_positive(db, seed_entities):
    """`render_template` has no inverted-section pass, so an inverted tag
    mails as literal text. Absent means "no deduction"."""
    _recovering(db, per_show_cents=700)
    gid = _gig(db)
    v = pl.email_vars(db, gid, 20, 20000, venue_name="Bobs Bar")
    assert v["pro_fee_applies"] == "1"
    assert "$7.00" in v["pro_fee_line"]
    assert v["pro_fee_amount"] == "$7.00"
    assert v["pro_fee_net"] == "$193.00"


# ── 4. the money path ─────────────────────────────────────────────────────

def _book(db, gig_id, artist_id=10, venue_id=20, pay=200.0, slot_id=None):
    from backend.routes.gigs import _create_booking_transaction
    _create_booking_transaction(db, gig_id, venue_id, artist_id, pay,
                                "2027-03-01", slot_id=slot_id)


def _payout(db, gig_id, artist_id=10):
    return db.execute(text(
        "SELECT amount_cents, artist_payout_cents, pro_license_deduction_cents "
        "FROM transactions WHERE gig_id = :g AND artist_id = :a "
        "AND transaction_type IN ('artist_payout','single','free_trial') "
        "ORDER BY id DESC LIMIT 1"), {"g": gig_id, "a": artist_id}).mappings().first()


def test_the_booking_carries_the_net_and_remembers_the_deduction(db, seed_entities):
    """The one that matters.

    The deduction reduces `amount_cents`, which is what makes it equivalent
    to the venue having posted a lower figure -- fee, charge, payout and
    1099 all follow from that one number. And the figure itself is
    SNAPSHOTTED, so the act's Payments tab can still explain the payout a
    year later when the venue's settings have moved on.
    """
    _recovering(db, per_show_cents=700)
    gid = _gig(db, pay=200.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    _book(db, gid, pay=200.0, slot_id=sid)
    row = _payout(db, gid)
    assert row is not None, "the booking wrote no payout row at all"
    assert row["amount_cents"] == 19300, "the payout must carry the NET pay"
    assert row["pro_license_deduction_cents"] == 700


def test_a_venue_not_recovering_books_the_whole_fee(db, seed_entities):
    """The control beside every assertion above: without it a function that
    always returns zero satisfies half this file."""
    gid = _gig(db, pay=200.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    _book(db, gid, pay=200.0, slot_id=sid)
    row = _payout(db, gid)
    assert row["amount_cents"] == 20000
    assert not row["pro_license_deduction_cents"]


def test_a_door_slot_is_not_deducted_at_booking(db, seed_entities):
    """Its guarantee is the booking figure and its real pay arrives with the
    receipts, so the deduction belongs to `/settle`. Taking it here would
    charge the act against a number that is not its pay."""
    _recovering(db, per_show_cents=700)
    gid = _gig(db, pay=100.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    db.execute(text("UPDATE gig_slots SET deal_type = 'door', door_pct = 20, "
                    "guarantee_cents = 10000 WHERE id = :s"), {"s": sid})
    db.commit()
    _book(db, gid, pay=100.0, slot_id=sid)
    row = _payout(db, gid)
    assert row["amount_cents"] == 10000, "the guarantee must book untouched"
    assert not row["pro_license_deduction_cents"]


def test_the_platform_fee_follows_the_net(db, seed_entities):
    """A consequence worth pinning rather than discovering: because the
    deduction moves `amount_cents`, the gig's fee base moves with it. That
    is the whole point of reducing the pay instead of routing a credit --
    one number, and every downstream figure derived from it."""
    db.execute(text("INSERT OR REPLACE INTO platform_settings "
                    "(setting_key, setting_value) VALUES "
                    "('platform_fee_percent', '10'), ('platform_min_fee', '0'), "
                    "('platform_fee_split', 'venue_only')"))
    db.commit()
    _recovering(db, per_show_cents=2000)
    gid = _gig(db, pay=200.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    _book(db, gid, pay=200.0, slot_id=sid)
    parent = db.execute(text(
        "SELECT amount_cents, venue_charge_cents FROM transactions "
        "WHERE gig_id = :g AND transaction_type = 'venue_charge'"),
        {"g": gid}).mappings().first()
    assert parent["amount_cents"] == 18000, "the gig's fee base is the net pay"
    assert parent["venue_charge_cents"] > 18000, "the venue still pays a fee"


def test_a_free_trial_booking_records_the_net_too(db, seed_entities):
    """The venue pays the act directly on this branch, so the deduction is
    between the two of them -- but the act's Payments tab reads this row, so
    the figure still has to be explainable."""
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, "
                    "payments_suspended, billing_mode) VALUES (20, 1, 'free_trial')"))
    db.commit()
    _recovering(db, per_show_cents=700)
    gid = _gig(db, pay=200.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    _book(db, gid, pay=200.0, slot_id=sid)
    row = _payout(db, gid)
    assert row["amount_cents"] == 19300
    assert row["pro_license_deduction_cents"] == 700


# ── 5. the disclosure, pinned at its source ───────────────────────────────

def _src(path):
    return open(path).read()


def _strip_py_comments(path):
    """Comments and docstrings out, so prose quoting a rule does not pass as
    the rule. Third time this has bitten in this repo."""
    src = _src(path)
    tree = ast.parse(src)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef, ast.Module)):
            ds = ast.get_docstring(node, clean=False)
            if ds:
                out.append(ds)
    body = re.sub(r'#.*', '', src)
    for ds in out:
        body = body.replace(ds, '')
    return body


def test_the_booking_email_carries_the_licensing_block():
    """At the SOURCE, not at the formatter. `_pro_license_vars` could be
    perfect and the booking email still say nothing, which is exactly the
    `$0 should be TBD` shape: three correct frontend fixes, all inert."""
    disp = _strip_py_comments('backend/services/email_dispatch.py')
    assert '_pro_license_vars(' in disp
    # Twice: the standard confirmation, and the APPROVAL copy -- which is
    # the only booking email an approved act receives, because
    # `approve_booking` skips the artist half of `send_booking_emails`.
    assert disp.count('**_pro_license_vars(') + disp.count('**(_pro_license_vars(') >= 2, (
        "the approval path is the one booking email an approved act gets; "
        "without the block there the deduction reaches that act nowhere"
    )
    tpl = _src('backend/email_templates.py')
    assert tpl.count('{{#pro_fee_applies}}') == 2
    assert tpl.count('{{/pro_fee_applies}}') == 2
    assert '{{^pro_fee' not in tpl, "there is no inverted-section pass"


def test_the_contract_states_it():
    """Both builders. The per-gig agreement is the document somebody signs;
    the preview is the screen a venue checks before its name goes out, and a
    preview silent about a deduction the signed copy carries is its own
    bug."""
    con = _strip_py_comments('backend/routes/contracts.py')
    assert 'pro_license' in con
    assert '_pro_note' in con, "the per-gig contract must append the clause"
    assert con.count('per_show_cents(db, venue_id)') >= 1, (
        "the preview has no gig, so it quotes the venue's own figure")


def test_the_gig_modal_tells_the_act_before_it_books():
    """A deduction discovered on the payout is the one shape of this feature
    that would be indefensible."""
    gm = _strip_py_comments('backend/routes/gig_modal.py')
    assert '"pro_fee": _pro_fee' in gm
    assert 'pro_deduction_cents' in gm
    js = _src('app/static/js/gig-modal.js')
    assert 'data.pro_fee' in js
    assert 'window.gfProFeeNote' in js


def test_the_payments_tab_explains_the_figure():
    """`gig_fee` on that row is already the net, so without this line the
    act sees a smaller number than the gig quoted and nothing saying why."""
    sc = _strip_py_comments('backend/routes/stripe_connect.py')
    assert 'pro_license_deduction_cents' in sc
    js = _src('app/static/js/artist-stripe-payment.js')
    assert 'pro_deduction' in js
    assert 'licensing' in js
    # The shared breakdown tooltip serves BOTH Payments tables, so one edit
    # reaches the venue's copy as well.
    assert 'pro_license_deduction_cents' in _src('app/static/js/api-globals.js')


def test_the_panel_lives_where_the_owner_asked_and_the_old_page_points_at_it():
    """Moved, not copied. `venue-email-center.html` is a whole page nothing
    loads because the live one became a tab and the old one was kept."""
    cal = _src('app/venue-create-gigs.html')
    assert 'id="ec-licensing"' in cal
    assert "switchEmailSubTab('licensing'" in cal
    assert 'id="pro_recover_from_artist"' in cal
    assert 'id="pro_per_show_dollars"' in cal
    edit = _src('app/venue-edit.html')
    assert 'proLicensingLink' in edit
    for dead in ('pro_ascap_number', 'proLicenseFileInput', 'pro_certified'):
        assert dead not in edit, (
            f"{dead} is still on the profile page, so there are two panels "
            "with one set of ids")


def test_the_cache_busters_moved_with_the_files():
    """A `typeof` guard with a stale cache-buster is an inert fix, which is
    exactly how `gfToday` shipped dead."""
    cal = _src('app/venue-create-gigs.html')
    assert 'venue-pro-licensing.js?v=' in cal, (
        "an unversioned script is the worst case for the `typeof` guard in "
        "switchEmailSubTab: the guard falls through and the tab does nothing")
    # Every page loading api-globals.js must agree, or the shared pay
    # tooltip explains the deduction on some pages and not others.
    import glob
    seen = set()
    for page in glob.glob('app/*.html'):
        for m in re.finditer(r'api-globals\.js\?v=(\d+)', _src(page)):
            seen.add(m.group(1))
    assert len(seen) == 1, f"api-globals.js is at mixed versions: {sorted(seen)}"


def test_the_panel_asks_the_shared_gate(db, seed_entities):
    """The three pro-license endpoints restated the access gate inline and
    every inline copy in this tree has turned out to be missing
    `deleted_at IS NULL` -- so a tombstoned venue passed."""
    from backend.routes import venues as vr
    vn = _strip_py_comments('backend/routes/venues.py')
    assert 'check_venue_access' in vn
    db.execute(text("UPDATE venues SET deleted_at = '2027-01-01' WHERE id = 20"))
    db.commit()
    with pytest.raises(Exception):
        vr.get_pro_licenses(20, user=_User(2), db=db)


# ── 6. the endpoints ──────────────────────────────────────────────────────

def test_the_panel_saves_and_reads_back_what_it_saved(db, seed_entities):
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {
        "licenses": [
            {"pro_name": "ASCAP", "license_number": "A-1",
             "expiration_date": "2027-12-31", "annual_fee_cents": 80000,
             "include_in_recovery": 1},
            {"pro_name": "BMI", "annual_fee_cents": 60000,
             "include_in_recovery": 1},
        ],
        "recovery": {"enabled": True, "pct": 50, "expected_shows": 100,
                     "per_show_cents": 700},
    }, user=_User(2), db=db)
    got = vr.get_pro_licenses(20, user=_User(2), db=db)
    fees = {l["pro_name"]: l["annual_fee_cents"] for l in got["licenses"]}
    assert fees == {"ASCAP": 80000, "BMI": 60000}
    rec = got["recovery"]
    assert rec["enabled"] is True
    assert rec["per_show_cents"] == 700
    assert rec["annual_total_cents"] == 140000
    assert rec["suggested_per_show_cents"] == 700
    assert rec["active"] is True


def test_a_save_that_omits_the_fee_does_not_blank_it(db, seed_entities):
    """A client that does not know about the column must not wipe the
    figures -- and a blank box is "not told", which is not the same answer
    as "this license is free"."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "annual_fee_cents": 80000,
         "include_in_recovery": 1}]},
        user=_User(2), db=db)
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "license_number": "A-2"}]},
        user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 80000
    # An explicitly empty value, though, really does clear it.
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "annual_fee_cents": ""}]},
        user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 0


def test_a_nonsense_setting_is_clamped_rather_than_refused(db, seed_entities):
    """The browser already holds the range; a refusal here would lose the
    rest of the save, which includes the license numbers."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"recovery": {
        "enabled": True, "pct": 5000, "expected_shows": 0,
        "per_show_cents": -40}}, user=_User(2), db=db)
    rec = vr.get_pro_licenses(20, user=_User(2), db=db)["recovery"]
    assert rec["pct"] == 100
    assert rec["expected_shows"] is None, "zero shows would divide by nothing"
    assert rec["per_show_cents"] == 0


# ── 7. the door, which settles after the show ─────────────────────────────

def test_a_door_deal_is_deducted_when_it_settles(db, seed_entities):
    """The other half of the door carve-out.

    A door slot takes nothing at booking, so if nothing took it at
    settlement the deduction would simply never happen on a door night --
    which is the silent half of a carve-out, and the shape a test of the
    booking path alone cannot see.

    `settled_pay_cents` and `gig_slots.pay` stay GROSS: they record what the
    act earned on the night, which is what the door maths and every report
    mean by settled pay. Only the transaction carries the net.
    """
    from backend.routes import door_settle as ds
    _recovering(db, per_show_cents=700)
    gid = _gig(db, pay=100.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    db.execute(text("UPDATE gig_slots SET deal_type = 'door', door_pct = 20, "
                    "guarantee_cents = 10000, artist_id = 10, status = 'booked' "
                    "WHERE id = :s"), {"s": sid})
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "amount_cents, venue_charge_cents, artist_payout_cents, commission_cents, "
        "status, transaction_type, slot_id, notes) "
        "VALUES (:g, 2, 1, 10, 10000, 10000, 10000, 0, 'scheduled', "
        "'artist_payout', :s, :n)"),
        {"g": gid, "s": sid, "n": f"Slot {sid}"})
    db.commit()

    ds.settle_door_deal(gid, sid, {"door_receipts_cents": 50000},
                        user=_User(2), db=db)

    slot = db.execute(text("SELECT pay, settled_pay_cents FROM gig_slots "
                           "WHERE id = :s"), {"s": sid}).mappings().first()
    # $100 guarantee + 20% of $500 receipts = $200 earned on the night.
    assert slot["settled_pay_cents"] == 20000, "the slot records the GROSS"
    assert abs(float(slot["pay"]) - 200.00) < 0.01

    row = _payout(db, gid)
    assert row["amount_cents"] == 19300, "the payout carries the net"
    assert row["pro_license_deduction_cents"] == 700


def test_re_settling_a_door_deal_does_not_compound_the_deduction(db, seed_entities):
    """The venue re-files its receipts. `final_pay_cents` is recomputed from
    the guarantee and the receipts each time, so the deduction applies to a
    fresh gross -- but a version that subtracted from the stored net would
    take it twice, and nothing on screen would say so."""
    from backend.routes import door_settle as ds
    _recovering(db, per_show_cents=700)
    gid = _gig(db, pay=100.00)
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id = :g"),
                     {"g": gid}).scalar()
    db.execute(text("UPDATE gig_slots SET deal_type = 'door', door_pct = 20, "
                    "guarantee_cents = 10000, artist_id = 10, status = 'booked' "
                    "WHERE id = :s"), {"s": sid})
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "amount_cents, venue_charge_cents, artist_payout_cents, commission_cents, "
        "status, transaction_type, slot_id, notes) "
        "VALUES (:g, 2, 1, 10, 10000, 10000, 10000, 0, 'scheduled', "
        "'artist_payout', :s, :n)"),
        {"g": gid, "s": sid, "n": f"Slot {sid}"})
    # A re-settle is gated on the PARENT charge still being 'scheduled', so
    # the parent has to exist for this case to reach the arithmetic at all.
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, "
        "amount_cents, venue_charge_cents, artist_payout_cents, "
        "commission_cents, status, transaction_type) "
        "VALUES (:g, 2, 2, 10000, 10000, 0, 0, 'scheduled', 'venue_charge')"),
        {"g": gid})
    db.commit()

    ds.settle_door_deal(gid, sid, {"door_receipts_cents": 50000},
                        user=_User(2), db=db)
    ds.settle_door_deal(gid, sid, {"door_receipts_cents": 50000},
                        user=_User(2), db=db)
    row = _payout(db, gid)
    assert row["amount_cents"] == 19300, "the second settle took it again"


# ── 8. the rendered email, not the variables dict ─────────────────────────
#
# `pro_fee_line` reaches the artist as `{{pro_fee_line}}` inside a
# `{{#pro_fee_applies}}` section, so a dict assertion passes even if the
# template stops carrying the block -- and the whole point of the paragraph
# is that somebody reads it. Same reasoning as
# `test_the_waitlist_paragraph_tells_the_truth.py`, whose harness this
# copies.

def _render(template_key, variables):
    """The REAL template through the REAL renderer."""
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES

    class _Svc:
        _HTML_SAFE_KEYS = EmailService._HTML_SAFE_KEYS
    # `render_template` takes the BODY, not the template record.
    body = TEMPLATES[template_key]["body"]
    return EmailService.render_template(_Svc(), body, variables)


def test_the_block_renders_into_the_booking_email(db, seed_entities):
    _recovering(db, per_show_cents=700)
    gid = _gig(db)
    v = pl.email_vars(db, gid, 20, 20000, venue_name="Bobs Bar")
    body = _render('artist_gig_booked', dict(v, artist_name='Alice',
                                             venue_name='Bobs Bar', pay='200.00'))
    assert '$7.00' in body, "the deduction never reached the rendered body"
    assert '$193.00' in body
    assert 'Public performance licensing' in body
    # No literal tags left behind, which is what a missing section pass or a
    # misspelled key looks like in a real inbox.
    assert '{{pro_fee' not in body


def test_a_night_with_no_deduction_renders_no_licensing_block(db, seed_entities):
    """The control. A section whose flag is empty is DELETED, so an
    unaffected act's email must read exactly as it did -- and an empty
    `{{pro_fee_line}}` with its label still around it would print a heading
    over nothing."""
    gid = _gig(db)
    v = pl.email_vars(db, gid, 20, 20000, venue_name="Bobs Bar")
    body = _render('artist_gig_booked', dict(v, artist_name='Alice',
                                             venue_name='Bobs Bar', pay='200.00'))
    assert 'licensing' not in body.lower()
    assert '{{pro_fee' not in body


def test_the_approval_email_renders_it_too(db, seed_entities):
    """The only booking confirmation an APPROVED act receives, because
    `approve_booking` skips the artist half of `send_booking_emails`."""
    _recovering(db, per_show_cents=700)
    gid = _gig(db)
    v = pl.email_vars(db, gid, 20, 20000, venue_name="Bobs Bar")
    body = _render('artist_booking_approved', dict(v, artist_name='Alice',
                                                   venue_name='Bobs Bar',
                                                   pay='200.00'))
    assert '$7.00' in body and '$193.00' in body
    assert '{{pro_fee' not in body


# ── 9. the panel pass of 2026-12-23 ───────────────────────────────────────
#
# The owner read the shipped panel and sent eight corrections at once. Three
# of them are behavior and five are layout; the layout half is pinned as
# source facts because there is no browser in this suite and jsdom has no
# layout engine, so nothing here measures rendering. What it CAN pin is the
# declaration that produces it and the document it ships in.

def _js_assigned(src, name):
    """The body of `name = function (...) { ... }`, brace-matched.

    `_js_body` below anchors on the `function <name>(` form and so cannot
    see a global published as an assignment, which is how every handler an
    inline `onclick=` reaches is written in this tree.
    """
    i = src.find(name + " = function")
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[j:k + 1]
    return ""


def _js_body(src, name):
    """The body of `function name(...) { ... }`, brace-matched. A whole-file
    search is what let an earlier check in this repo match an identical line
    in a sibling function."""
    i = src.find("function " + name + "(")
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[j:k + 1]
    return ""


def test_the_checklist_routes_a_new_venue_to_the_panel():
    """*"make sure a new venue the checklist they have to complete routes to
    the correct page for PRO licensing since we moved its location."* There
    was no such step before: the panel sat on the profile page, which this
    list reaches only as "Edit Venue Profile", and it moved to a sub-tab."""
    from backend.routes import onboarding as ob
    task = [t for t in ob.VENUE_TASKS if t["key"] == "pro_licensing"]
    assert task, "a new venue is never routed to the licensing panel"
    assert task[0]["mandatory"] is False, (
        "a mandatory task that is not complete sets all_complete false, which "
        "is what refuses the Add Gig modal -- so this would stop every venue "
        "posting a gig until it opened a panel whose fields are all optional")

    # The browser half. The step is useless if its NAV entry names a tab or
    # a sub-tab that is not there, and `switchTab` / `switchEmailSubTab`
    # both return SILENTLY on a name they do not know.
    js = _src('app/static/js/onboarding-checklist.js')
    nav = js[js.find("const VENUE_NAV"):js.find("const ARTIST_NAV")]
    assert "pro_licensing" in nav, "the task has no route in the browser"
    entry = nav[nav.find("pro_licensing"):]
    entry = entry[:entry.find("},", entry.find("subtab"))]
    assert "'emailcenter'" in entry, entry
    assert "switchEmailSubTab" in entry and "'licensing'" in entry, entry

    # And the two things that selector has to find really are in the page.
    cal = _src('app/venue-create-gigs.html')
    assert "switchTab('emailcenter'" in cal
    assert "switchEmailSubTab('licensing'" in cal
    assert 'id="ec-licensing"' in cal


def test_an_existing_venue_is_not_re_nagged_by_the_new_step(db):
    """Adding a row to VENUE_TASKS makes `all_complete` false again for every
    venue that had already finished, which re-opens the setup popup at them --
    the exact nag the 2026-11-16 pass went to lengths to stop. So the
    migration seeds a visit for every venue that predates the step.

    The statement is read OUT of `db.py` rather than restated here: a copy
    would keep passing after the real one was edited."""
    src = _src('backend/db.py')
    i = src.find("'pro_licensing', CURRENT_TIMESTAMP")
    assert i > 0, "no backfill, so every finished venue is nagged again"
    start = src.rfind("INSERT OR IGNORE INTO onboarding_visits", 0, i)
    end = src.find('"""', i)
    stmt = src[start:end].strip()

    db.execute(text("CREATE TABLE IF NOT EXISTS onboarding_visits ("
                    "  id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT, "
                    "  entity_id INTEGER, task_key TEXT, visited_at DATETIME, "
                    "  UNIQUE(entity_type, entity_id, task_key))"))
    db.execute(text("INSERT INTO venues (id, venue_name, created_at) "
                    "VALUES (901, 'Old Room', '2026-06-01 10:00:00')"))
    db.execute(text("INSERT INTO venues (id, venue_name, created_at) "
                    "VALUES (902, 'New Room', '2027-01-04 10:00:00')"))
    # An old row with no timestamp at all is still an old row.
    db.execute(text("INSERT INTO venues (id, venue_name) VALUES (903, 'No Date')"))
    db.commit()

    db.execute(text(stmt))
    db.execute(text(stmt))            # idempotent: it runs on every startup
    db.commit()
    seeded = {r[0] for r in db.execute(text(
        "SELECT entity_id FROM onboarding_visits "
        " WHERE task_key = 'pro_licensing'")).fetchall()}
    assert 901 in seeded and 903 in seeded, seeded
    assert 902 not in seeded, (
        "a venue created after the step was added is the venue the step "
        "exists for, and the seed would hide it")


def test_the_tab_says_pro_licensing_and_still_answers_to_licensing():
    """The label changed and the ADDRESS did not -- the same split as
    `lineup` the tab versus "Gig Line-Up" the label. Renaming the address
    would break `&sub=licensing`, the checklist route, the suspension
    dialog's way in and the profile page's pointer, all silently."""
    cal = _src('app/venue-create-gigs.html')
    assert ">PRO Licensing</button>" in cal, "the sub-tab still reads Licensing"
    assert "switchEmailSubTab('licensing', this)" in cal
    assert 'id="ec-licensing"' in cal
    assert "&sub=licensing" in _src('app/static/js/venue-edit-init.js')


def test_the_uploaded_license_link_is_in_the_row_and_title_cased():
    """*"on each PRO line, if a license is uploaded we have below the PRO
    line, 'View uploaded license', capitalize each word, and, move this icon
    and words to the same line as everything else for that PRO."*

    Two call sites draw this link -- the load and the upload -- so a Title
    Case label in one of them only reads as a rendering fault."""
    js = _src('app/static/js/venue-pro-licensing.js')
    assert js.count("View Uploaded License") == 1, (
        "more than one speller, or none: the label lives in `_fileCell`")
    assert "View uploaded license" not in js
    body = _js_body(js, "_fileCell")
    assert "View Uploaded License" in body and "&#128196;" in body
    # Both drawers go through it.
    assert js.count("_fileCell(") >= 3, "a call site still builds its own anchor"
    # IN the row, which is a POSITION and not a presence: the old shape kept
    # the same id and the same anchor and merely sat after the row's closing
    # tag, so every "is the link there?" assertion passed against it.
    rows = _js_body(js, "_rowHtml")
    close = rows.rfind("+ '</div>'")
    cell = rows.find('_file" class="pro-file-cell"')
    assert 0 < cell < close, (
        "the uploaded-license link is outside the row again, so it draws on "
        "its own line under the PRO")
    assert "margin: -4px 0 8px 86px" not in js, (
        "the old under-the-row position is still being written")


def test_the_license_number_box_is_bounded():
    """*"Shorten the License Number text box, no need for more than 20
    characters to be shown."* It used to be the row's `1fr`, so it took every
    spare pixel and pushed the rest right. Widened to 30 characters the same
    day (*"let's add 10 characters to the License Number text box"*): 286px
    is 30 digits at 0.85rem system-ui (259.5px, measured) plus the 26px of
    chrome every input in `gigsfill.css` carries. The box is still BOUNDED,
    which is the property -- the `size` attribute agrees with the track and
    decides nothing, the input being `width: 100%`."""
    css = _src('app/venue-create-gigs.html')
    i = css.find(".pro-license-row {")
    rule = css[i:css.find("}", i)]
    assert "286px" in rule, rule
    # The FLEXIBLE track is the file column in the middle, which is what keeps
    # Expires / Annual Fee / Upload at the same place on every row whether or
    # not a PDF is attached.
    cols = rule[rule.find("grid-template-columns:"):]
    cols = cols[:cols.find(";")]
    tracks = [t.strip() for t in cols.split(":", 1)[1].split()]
    assert tracks.index("minmax(0,") == 2, tracks
    # And the LAST track is a number, not `auto`. An `auto` track sizes to
    # its own content, and the heading row's last cell is empty while the
    # row's holds the Upload button -- so the heading row gave its flexible
    # track ~75px more and every heading from Expires rightward sat that far
    # right of the box it heads. Identical template strings are not enough
    # on their own; this is the half that makes them resolve alike.
    assert tracks[-1] != "auto;" and tracks[-1] != "auto", tracks
    assert 'size="30"' in _src('app/static/js/venue-pro-licensing.js')


def test_the_headings_line_up_with_the_boxes_they_head():
    """*"just make sure these headers are left justified for each of their
    columns, now they don't line up very well."* A heading sits at its
    track's left edge; the text inside an input starts 13px in (10px padding
    plus a 1px border, from `gigsfill.css`)."""
    css = _src('app/venue-create-gigs.html')

    def _tracks(sel):
        i = css.find(sel + " {")
        assert i > 0, sel
        rule = css[i:css.find("}", i)]
        c = rule[rule.find("grid-template-columns:"):]
        return " ".join(c[:c.find(";")].split())

    assert _tracks(".pro-license-row") == _tracks(".pro-license-head"), (
        "the headings and the cells they head are on different tracks, so "
        "nothing below them can line up")
    # The two columns that hold an input, and only those, carry the inset.
    assert ".pro-license-head > :nth-child(2)" in css
    assert ".pro-license-head > :nth-child(4) { padding-left: 13px; }" in css
    # Eight cells in the heading row and eight in the row, so column n heads
    # column n. It was six until 2026-12-23, when Remind Me and then Recover
    # went in -- a cell added to one and not the other shifts every heading
    # after it, which is the misalignment this test exists for.
    head = css[css.find('<div class="pro-license-head">'):]
    head = head[:head.find("</div>")]
    assert head.count("<span>") == 8, head
    row = _js_body(_src('app/static/js/venue-pro-licensing.js'), "_rowHtml")
    assert row.count("class=\"pro-fld-lbl\"") == 5, (
        "one caption per labelled cell: License number, Expires, Remind me, "
        "Annual fee, Recover")


def test_every_calculator_box_has_the_same_edges():
    """*"the $ and % signs are making the text boxes shift so it looks bad,
    align all text boxes, move the symbols just outside of them."*

    The mechanism is that the symbol cell is PRESENT AND EMPTY on the rows
    that have no symbol. A cell that collapses when empty puts the shift
    straight back, so this is the assertion that matters."""
    cal = _src('app/venue-create-gigs.html')
    calc = cal[cal.find('id="proRecoveryCalc"'):]
    calc = calc[:calc.find('id="proRecoveryExplain"')]
    cells = calc.count('class="pro-calc-val"')
    assert cells == 4, (cells, "the annual total, the two numbers and the "
                               "per-show figure all share one value column")
    assert calc.count('class="pro-sym"') == 8, (
        "eight symbol cells for four rows -- one before and one after each "
        "box, empty where there is no symbol")
    # No box carries its own width any more; the track does.
    assert "width: 92px" not in calc, calc[:200]
    css = _src('app/venue-create-gigs.html')
    i = css.find(".pro-calc-val {")
    rule = css[i:css.find("}", i)]
    assert "grid-template-columns: 14px 96px 14px" in rule, rule


def test_the_panel_does_not_refresh_the_page_after_a_save():
    """*"Changing an option, we show 'Saved', and the page refreshes and we
    leave this tab. don't refresh the page after save."*

    Every box here auto-saves 600ms after the last keystroke, so the reload
    landed 1.1s later and took the focus and the sub-tab with it."""
    wrapper = _src('app/static/js/gf-reload-after-save.js')
    skip = wrapper[wrapper.find("var SKIP = ["):]
    skip = skip[:skip.find("];")]
    # Comments OUT first: this list is half prose, and the comment beside the
    # new entry names `/api/venues/{id}` -- which a regex scan reads as a
    # pattern and which matches almost every write on the site.
    skip = re.sub(r'/\*.*?\*/', '', skip, flags=re.S)
    pats = re.findall(r'/((?:[^/\\\n]|\\.)+)/', skip)
    assert pats, skip
    for url in ('/api/venues/21/pro-licenses',
                '/api/venues/21/pro-licenses/ASCAP/upload'):
        assert any(re.search(p, url) for p in pats), (
            url, "a save in this panel still reloads the page")
    # A write that is NOT this panel's must still refresh, or the entry is a
    # blanket repeal rather than a carve-out.
    assert not any(re.search(p, '/api/venues/21/lineup/pick') for p in pats)

    # The warranty box goes through the SHARED venue endpoint, which cannot
    # be on that list -- every other caller of it does want the refresh. So
    # it opts out for itself, and the opt-out has to be in THAT function:
    # `_save` is covered by the skip list and would hide a regression here.
    panel = _src('app/static/js/venue-pro-licensing.js')
    assert "gfSuppressReload" in _js_body(panel, "_saveCert"), (
        "ticking the warranty box throws the venue back to the calendar tab")


def test_a_suspended_venue_can_still_reach_its_license_records(db, seed_entities):
    """*"yes let them read while suspended."* The server gates none of the
    three `pro-licenses` endpoints, so the non-dismissible wall on this page
    was the only thing in the way."""
    guard = _src('app/static/js/venue-payment-guard.js')
    assert "PRO Licensing" in guard, "the wall has no way into the panel"
    i = guard.find("'📄 PRO Licensing'")
    assert i > 0, guard[:200]
    arm = guard[i:guard.find("{ text: '💳 Go to Payments'", i)]
    assert "'emailcenter'" in arm and "'licensing'" in arm, arm
    assert "sub=licensing" in arm, (
        "a page with no Settings tab -- venue-edit in notice mode -- must "
        "still land on the panel rather than the bare calendar")
    # The wall is closed, not weakened: the gig-save gate reads this flag and
    # must still re-open the dialog.
    assert "suspensionActive = false" not in arm, arm

    # And the server really does let the read through, so the frontend is
    # not offering something that 403s.
    from backend.routes import venues as vr
    db.execute(text("UPDATE venues SET payment_status = 'suspended' WHERE id = 20"))
    db.commit()
    out = vr.get_pro_licenses(20, user=_User(2), db=db)
    assert "licenses" in out and "recovery" in out


def test_the_dead_ipad_override_is_gone():
    """`mobile.css` carried four `!important` grid-area rules aimed at the
    panel as it stood on `venue-edit.html`. The panel moved; the rules did
    not, and `venue-create-gigs.html` loads that sheet too -- so a dead fix
    silently out-shouted the live one on every touch device."""
    mob = _src('app/static/css/mobile.css')
    body = re.sub(r'/\*.*?\*/', '', mob, flags=re.S)
    assert ".pro-license-row" not in body, (
        "the iPad override is still declared and still beats the page's own "
        "grid wherever `pointer: coarse` matches")
    assert "pro-license-row" in mob, (
        "the tombstone went too -- the next reader re-adds the rule")


def test_nothing_spells_it_the_british_way():
    """The owner, 2026-12-23: change the British spelling to `license`
    everywhere. The house rule is US spelling in prose and copy and never in
    identifiers -- there were no identifiers here, every occurrence was a
    word, which is why a blanket sweep was safe.

    Asserted over RAW text, comments included, because a comment is copy too:
    this is a spelling rule and not a behavior one, so the usual
    strip-the-comments-first correction does not apply. The cost is that this
    file may not quote the misspelling either."""
    import subprocess
    files = subprocess.run(["git", "ls-files"], capture_output=True,
                           text=True, check=True).stdout.split()
    bad = []
    for f in files:
        if not f.endswith((".py", ".js", ".html", ".css", ".md")):
            continue
        try:
            # Spelled in two halves on purpose: written out, the needle
            # is a match in this very file and the sweep fails on itself.
            if ("li" + "cence") in open(f, encoding="utf-8").read().lower():
                bad.append(f)
        except (OSError, UnicodeDecodeError):
            continue
    assert not bad, bad
    # The presence half: a spelling sweep whose search is broken reports a
    # clean tree.
    assert "license" in _src('backend/services/pro_license.py').lower()


# ── 10. taking the uploaded file back off ─────────────────────────────────
#
# 2026-12-23, the owner, having first asked for a Delete beside Upload that
# would clear the number and the expiry as well: *"or if better, just have a
# 'Remove' button next to the uploaded file so user can delete it. then, user
# can just erase the text boxes if they don't want anything entered"*.
#
# That is the shape built, and the difference is what the control can
# promise. Beside the link it means THIS FILE, it exists only while there is
# a file, and nobody can press it without having seen what it takes away.
# Beside Upload it would have had to reach two boxes the venue can already
# clear by looking at them -- and those boxes save an empty value as NULL
# through the panel's own PUT, which is the half that makes the smaller
# control sufficient rather than merely tidier.


def _attached(db, venue_id=20, pro="ASCAP",
              path="/app/static/uploads/venue/20/pro_licenses/ascap_abc12345.pdf",
              number="A-1", fee=80000):
    db.execute(text(
        "INSERT INTO pro_licenses (venue_id, pro_name, license_number, "
        "annual_fee_cents, license_file_path) "
        "VALUES (:v, :p, :n, :f, :path)"),
        {"v": venue_id, "p": pro, "n": number, "f": fee, "path": path})
    db.commit()


def test_removing_the_file_keeps_the_row_and_everything_else_in_it(db, seed_entities):
    """The row is NOT deleted.

    `pro_licenses` is upserted on `(venue_id, pro_name)` and carries
    `annual_fee_cents` -- the figure the whole recovery calculator is built
    on. A DELETE of the row would take the annual fee with it, the suggested
    per-show figure would silently change, and nothing on screen would
    explain where it went.
    """
    from backend.routes import venues as vr
    _attached(db)
    out = vr.delete_pro_license_file(20, "ASCAP", user=_User(2), db=db)
    assert out["file_path"] is None

    row = db.execute(text(
        "SELECT license_number, annual_fee_cents, license_file_path "
        "  FROM pro_licenses WHERE venue_id = 20 AND pro_name = 'ASCAP'"
    )).mappings().fetchone()
    assert row is not None, "the row was deleted, taking the annual fee with it"
    assert row["license_file_path"] is None
    assert row["license_number"] == "A-1", (
        "the number is the venue's to clear, in front of them, in its own box")
    assert row["annual_fee_cents"] == 80000


def test_removing_the_file_deletes_it_from_disk(db, seed_entities, tmp_path,
                                                monkeypatch):
    """The bytes go too, not just the pointer. The upload writes relative to
    the process CWD, so the test moves the CWD rather than writing into the
    real `app/static/uploads` tree -- a root-owned file left there is the
    `chown www-data` trap in another costume."""
    from backend.routes import venues as vr
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "app" / "static" / "uploads" / "venue" / "20" / "pro_licenses"
    folder.mkdir(parents=True)
    f = folder / "ascap_abc12345.pdf"
    f.write_bytes(b"%PDF-1.4 not really")
    _attached(db)

    vr.delete_pro_license_file(20, "ASCAP", user=_User(2), db=db)
    assert not f.exists(), "the pointer was cleared and the PDF left on disk"


@pytest.mark.parametrize("stored,why", [
    ("/app/static/uploads/venue/21/pro_licenses/theirs.pdf",
     "another venue's folder"),
    ("/app/static/uploads/venue/20/pro_licenses/../../../../secret.pdf",
     "a traversal out of the venue's own folder"),
    ("/etc/passwd", "an absolute path that was never ours"),
])
def test_a_path_outside_the_venues_own_folder_is_cleared_but_never_unlinked(
        db, seed_entities, tmp_path, monkeypatch, stored, why):
    """The stored path is a STRING, not a fact.

    Every unlink in this tree that trusted one has had to be fixed. So the
    column is cleared either way -- the venue asked for the file to go and a
    pointer that cannot be cleared is a dead button -- and the bytes are
    touched only when the path really resolves inside this venue's own
    licensing folder.
    """
    from backend.routes import venues as vr
    monkeypatch.chdir(tmp_path)
    victim = tmp_path / stored.lstrip("/")
    victim.parent.mkdir(parents=True, exist_ok=True)
    victim.write_bytes(b"not yours")
    _attached(db, path=stored)

    vr.delete_pro_license_file(20, "ASCAP", user=_User(2), db=db)
    assert victim.exists(), f"unlinked a file in {why}"
    row = db.execute(text(
        "SELECT license_file_path FROM pro_licenses "
        " WHERE venue_id = 20 AND pro_name = 'ASCAP'")).fetchone()
    assert row[0] is None, "the pointer survived, so the button reads as dead"


def test_a_file_that_is_already_gone_still_clears_the_pointer(db, seed_entities,
                                                              tmp_path, monkeypatch):
    """Which is why the column is cleared and committed BEFORE the unlink is
    attempted: a row whose file was lost must not be the one row the venue
    can never tidy up."""
    from backend.routes import venues as vr
    monkeypatch.chdir(tmp_path)
    _attached(db)
    vr.delete_pro_license_file(20, "ASCAP", user=_User(2), db=db)
    row = db.execute(text(
        "SELECT license_file_path FROM pro_licenses "
        " WHERE venue_id = 20 AND pro_name = 'ASCAP'")).fetchone()
    assert row[0] is None


def test_the_pointer_is_cleared_before_the_unlink_is_tried():
    """A POSITION, not a presence: both orderings contain the same lines, and
    with the unlink first a permissions failure on the file leaves the row
    pointing at something the venue has already been told has gone."""
    vn = _strip_py_comments('backend/routes/venues.py')
    i = vn.find("def delete_pro_license_file")
    body = vn[i:vn.find("\n@router", i + 10)]
    assert body, "the delete endpoint is gone"
    clear = body.find("license_file_path = NULL")
    commit = body.find("db.commit()")
    # The unlink itself lives in `_unlink_pro_file` since 2026-12-23 (the
    # whole-row Delete reaches it too), so the ORDER is pinned on the call.
    unlink = body.find("_unlink_pro_file(")
    assert 0 < clear < commit < unlink, (clear, commit, unlink)
    assert "os.remove(" not in body, (
        "a second unlink beside the shared one -- two copies of a "
        "containment check is a copy that drifts")
    # And the same order in the whole-row Delete, which really does remove
    # the row: the bytes go last there too.
    j = vn.find("def delete_pro_license(")
    rowbody = vn[j:vn.find("\n@router", j + 10)]
    assert rowbody, "the row delete endpoint is gone"
    r_del = rowbody.find("DELETE FROM pro_licenses")
    r_commit = rowbody.find("db.commit()")
    r_unlink = rowbody.find("_unlink_pro_file(")
    assert 0 < r_del < r_commit < r_unlink, (r_del, r_commit, r_unlink)


def test_a_row_that_has_nothing_attached_is_not_a_refusal(db, seed_entities):
    """404 here would put a refusal on screen for a button the venue can only
    have pressed because a file WAS showing, which reads as a fault rather
    than as the no-op it is."""
    from backend.routes import venues as vr
    out = vr.delete_pro_license_file(20, "BMI", user=_User(2), db=db)
    assert out["file_path"] is None


@pytest.mark.parametrize("crafted", ["../../etc", "ascap/../../..", "", "ASCAP;rm"])
def test_a_crafted_pro_name_is_refused_on_the_way_out_too(db, seed_entities,
                                                          crafted):
    """`pro_name` reaches a path on disk in BOTH directions, so both doors
    gate it.

    The gate stopped being a five-name whitelist on 2026-12-23 -- it cannot
    survive a venue adding licenses of its own -- and became
    `_resolve_pro_name`: one of the four fixed PROs, or a license this venue
    really has. So a crafted name is refused either as unstorable (400) or as
    nothing this venue holds (404); what matters is that it is REFUSED, and
    that nothing resolves to a row."""
    from fastapi import HTTPException
    from backend.routes import venues as vr
    with pytest.raises(HTTPException) as e:
        vr.delete_pro_license_file(20, crafted, user=_User(2), db=db)
    assert e.value.status_code in (400, 404), e.value.status_code
    # The same name on the way IN, because the filename is built from it.
    with pytest.raises(HTTPException) as e2:
        vr._resolve_pro_name(db, 20, crafted)
    assert e2.value.status_code in (400, 404), e2.value.status_code


def test_the_pro_name_gate_is_one_gate():
    """One gate, asked by every door that touches a file.

    It was `_PRO_UPLOAD_NAMES`, a frozen set of five codes, until 2026-12-23
    -- which a venue adding licenses of its own cannot live with, and a
    whitelist that admits anything is a whitelist in name only. The question
    is now "does this venue have a license by this name?" and the answer
    lives in `_resolve_pro_name`. The old set is DELETED rather than left
    beside it: a dead validator with a confident comment is what the next
    reader calls again."""
    vn = _strip_py_comments('backend/routes/venues.py')
    assert "_PRO_ALLOWED" not in vn, "the upload's local copy is back"
    assert "_PRO_UPLOAD_NAMES" not in vn, (
        "the retired whitelist is back; two gates for one question")
    assert vn.count("def _resolve_pro_name(") == 1
    for fn in ("def upload_pro_license", "def delete_pro_license_file"):
        i = vn.find(fn)
        assert i > 0, fn
        body = vn[i:vn.find("\n@router", i + 10)]
        assert "_resolve_pro_name(" in body, fn
    # And the filename is built from the SLUG, never from the name itself --
    # which is the reason the whitelist existed at all.
    up = vn[vn.find("def upload_pro_license"):]
    up = up[:up.find("\n@router", 10)]
    fn_line = [l for l in up.splitlines() if "filename =" in l]
    assert fn_line and "_pro_file_slug(" in fn_line[0], fn_line
    k = vn.find("def _pro_file_slug(")
    slug = vn[k:vn.find("\ndef ", k + 10)]
    assert "[^a-z0-9]" in slug, (
        "the slug stopped stripping to [a-z0-9], so a name reaches the path")


def test_the_remove_sits_beside_the_file_and_nowhere_else():
    """Beside the LINK, not beside Upload. The cell is drawn only when there
    is a path, so the control cannot exist with nothing to remove -- which is
    the whole reason this shape needs no "nothing attached" state."""
    js = _src('app/static/js/venue-pro-licensing.js')
    cell = _js_body(js, "_fileCell")
    # Reached by DELEGATION since 2026-12-23, not by an inline onclick: a
    # license the venue named itself can carry an apostrophe, and `_esc`
    # turns that into `&#39;`, which the HTML parser hands straight back to
    # the JS parser as a bare quote.
    assert "data-pro-remove-file" in cell, "the Remove button left the cell"
    assert ">Remove<" in cell
    rows = _js_body(js, "_rowHtml")
    assert "data-pro-remove-file" not in rows, (
        "a file Remove is drawn with the row, so it shows on a PRO with no "
        "file attached")
    assert ">Upload<" in rows, "the presence half: this slice still finds buttons"
    assert "onclick=" not in rows and "onclick=" not in cell, (
        "a license name is being written into an inline handler again")


def test_a_refused_remove_puts_the_file_back_on_screen():
    """An empty cell says the file has gone. Leaving it empty after a refusal
    is the screen stating the opposite of the truth, and the venue's next
    move is to stop looking for a file that is still there."""
    js = _src('app/static/js/venue-pro-licensing.js')
    body = _js_body(js, "_removeFile")
    assert body, "the remover is gone"
    captured = body.find("var prev =")
    wiped = body.find("Removing...")
    restored = body.find("fileEl.innerHTML = prev")
    assert 0 < captured < wiped, (
        "the cell is overwritten before its contents are captured, so there "
        "is nothing to put back")
    assert restored > wiped, "a refusal leaves the cell empty"
    # And the reason reaches the screen rather than a hardcoded word.
    assert "gfErrText" in body


def test_removing_asks_first_and_names_what_it_is_not_touching():
    """Deleting somebody's own uploaded document is not undoable. The
    confirmation is also the only place the venue is told the number and the
    expiry are untouched -- "Remove" on a license row could reasonably be
    read as removing the license."""
    js = _src('app/static/js/venue-pro-licensing.js')
    handler = _js_assigned(js, "window.gfRemoveProLicenseFile")
    assert handler, "the handler is gone or is no longer an assignment"
    handler = re.sub(r"/\*.*?\*/", "", handler, flags=re.S)
    # Not merely PRESENT -- reached. Dropping the `typeof` condition leaves
    # the whole confirmation below an unconditional early return, which is a
    # one-click irreversible delete with every "is showConfirm there?"
    # assertion still green; that mutation survived the first draft.
    before = handler[:handler.find("_removeFile(")]
    assert "typeof window.showConfirm !== 'function'" in before, (
        "the straight-to-delete path is no longer the fallback arm")
    assert "showConfirm(" in handler
    low = handler.lower()
    for word in ("license number", "expiry date", "cannot be recovered"):
        assert word in low, word
    # `gf-modals` keeps a dialog OPEN when a handler returns a Promise, so an
    # async handler closes its own dialog before its first await -- otherwise
    # the failure path writes its status line behind a live confirmation.
    assert "closeAllModals()" in handler
    assert handler.find("closeAllModals()") < handler.find("await "), (
        "the dialog is closed after the first await")


def test_the_remove_endpoint_asks_the_shared_gate(db, seed_entities):
    """Same gate as its three siblings, and never a fifth inline copy of it:
    every inline copy in this tree has turned out to be missing
    `deleted_at IS NULL`."""
    from backend.routes import venues as vr
    _attached(db)
    db.execute(text("UPDATE venues SET deleted_at = '2027-01-01' WHERE id = 20"))
    db.commit()
    with pytest.raises(Exception):
        vr.delete_pro_license_file(20, "ASCAP", user=_User(2), db=db)


def test_the_remove_is_not_a_page_refresh(db, seed_entities):
    """The DELETE is a non-GET, so the site-wide refresh wrapper would fire
    on it -- and this panel is the one place a refresh is wrong, because it
    auto-saves as you type. The existing skip entry has to cover the file
    paths and not only the settings PUT."""
    import re as _re
    src = _src('app/static/js/gf-reload-after-save.js')
    src = _re.sub(r"/\*.*?\*/", "", src, flags=_re.S)
    pats = _re.findall(r"/(\\\/[^\n]*?)/,?\n", src)
    url = "/api/venues/20/pro-licenses/ASCAP/upload"
    assert any(_re.search(p.replace("\\/", "/"), url) for p in pats), pats


# ══════════════════════════════════════════════════════════════════════════
# 11. a license of the venue's own
#
# 2026-12-23, the owner: *"how about adding below the 4 PROs we currently
# have, an + ADD License button, clicking this allows the user to create
# other PROs or things they want to keep track of."*
#
# The four stay fixed and are the panel's structure. Anything added is the
# venue's own and can be deleted -- which is the half that has to exist,
# because the save endpoint CREATES a row for any name it is handed, so
# without a delete a mis-typed name is on screen for ever.
# ══════════════════════════════════════════════════════════════════════════

def test_a_venue_can_add_a_license_of_its_own(db, seed_entities):
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "SOCAN", "license_number": "S-9",
         "annual_fee_cents": 12000},
    ]}, user=_User(2), db=db)
    row = db.execute(text(
        "SELECT pro_name, license_number, annual_fee_cents FROM pro_licenses "
        " WHERE venue_id = 20"), ).mappings().first()
    assert row["pro_name"] == "SOCAN"
    assert row["license_number"] == "S-9"
    assert row["annual_fee_cents"] == 12000


def test_an_added_licenses_fee_counts_toward_the_recovery_total(db, seed_entities):
    """`annual_total_cents` has always summed every row, so an added license
    is in the total whether or not anybody meant it to be -- and the panel's
    own sum has to agree, or it suggests a figure the server will not."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "annual_fee_cents": 80000,
         "include_in_recovery": 1},
        {"pro_name": "Jukebox license", "annual_fee_cents": 20000,
         "include_in_recovery": 1},
    ]}, user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 100000
    # And it is named in `fees_by_pro`, which used to zero-fill the four and
    # drop everything else -- a missing key reads as a missing fee.
    fees = pl.fees_by_pro(db, 20)
    assert fees["Jukebox license"] == 20000
    assert fees["BMI"] == 0


def test_the_four_standard_pros_cannot_be_deleted(db, seed_entities):
    """They are the panel's structure. A DELETE would take the annual fee --
    the figure the calculator rests on -- and the panel would draw the row
    back empty on the next render, so the total would change with nothing on
    screen to explain it."""
    from fastapi import HTTPException
    from backend.routes import venues as vr
    _attached(db, pro="ASCAP", fee=80000)
    for name in ("ASCAP", "ascap", "BMI"):
        with pytest.raises(HTTPException) as e:
            vr.delete_pro_license(20, name, user=_User(2), db=db)
        assert e.value.status_code == 400
        assert "cannot be removed" in str(e.value.detail)
    # The row -- and the fee on it -- is still there. Read the COLUMN, not
    # the recovery total: `_attached` does not tick Recover, and since
    # 2026-12-23 an unticked fee is deliberately not in that sum.
    assert db.execute(text("SELECT annual_fee_cents FROM pro_licenses "
                           " WHERE venue_id = 20")).scalar() == 80000


def test_deleting_an_added_license_takes_its_row_its_claims_and_its_file(
        db, seed_entities, tmp_path, monkeypatch):
    from backend.routes import venues as vr
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "app/static/uploads/venue/20/pro_licenses"
    folder.mkdir(parents=True)
    f = folder / "socan_abc12345.pdf"
    f.write_bytes(b"%PDF-1.4 x")
    _attached(db, pro="SOCAN", fee=15000,
              path="/app/static/uploads/venue/20/pro_licenses/socan_abc12345.pdf")
    lic_id = db.execute(text(
        "SELECT id FROM pro_licenses WHERE venue_id = 20")).scalar()
    db.execute(text("INSERT INTO pro_license_alerts "
                    "(pro_license_id, venue_id, expiration_date, tier) "
                    "VALUES (:l, 20, '2027-01-01', '30')"), {"l": lic_id})
    db.commit()

    out = vr.delete_pro_license(20, "SOCAN", user=_User(2), db=db)
    assert out["status"] == "removed"
    assert db.execute(text(
        "SELECT COUNT(*) FROM pro_licenses WHERE venue_id = 20")).scalar() == 0
    # The claims go too: a license re-added under the same name must not find
    # its reminders already "sent".
    assert db.execute(text(
        "SELECT COUNT(*) FROM pro_license_alerts")).scalar() == 0
    assert not f.exists()


def test_deleting_a_license_that_is_already_gone_is_not_a_refusal(db, seed_entities):
    """A 404 would put a refusal on screen for a button the venue can only
    have pressed because the row WAS showing."""
    from backend.routes import venues as vr
    out = vr.delete_pro_license(20, "Nothing here", user=_User(2), db=db)
    assert out["status"] == "removed"


def test_a_second_row_cannot_be_minted_by_changing_the_case(db, seed_entities):
    """`UNIQUE(venue_id, pro_name)` is case-SENSITIVE in SQLite, so without
    the fold a venue would get two rows the panel draws twice and
    `annual_total_cents` sums twice."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "Jukebox License", "annual_fee_cents": 10000}]},
        user=_User(2), db=db)
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "jukebox license", "annual_fee_cents": 10000}]},
        user=_User(2), db=db)
    rows = db.execute(text(
        "SELECT pro_name FROM pro_licenses WHERE venue_id = 20")).fetchall()
    assert len(rows) == 1, rows
    # The STORED spelling wins -- it is the one the venue has been looking at.
    assert rows[0][0] == "Jukebox License"
    assert db.execute(text("SELECT annual_fee_cents FROM pro_licenses "
                           " WHERE venue_id = 20")).scalar() == 10000


def test_a_fixed_pro_added_in_lower_case_folds_to_the_canonical_row(db, seed_entities):
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ascap", "annual_fee_cents": 50000}]},
        user=_User(2), db=db)
    rows = db.execute(text(
        "SELECT pro_name FROM pro_licenses WHERE venue_id = 20")).fetchall()
    assert [r[0] for r in rows] == ["ASCAP"]


@pytest.mark.parametrize("bad", ["", "   ", "x" * 41, "ok\u0000name", "a\x07b"])
def test_a_name_that_cannot_be_stored_is_skipped_not_refused(db, seed_entities, bad):
    """Skipped and not 400'd: this endpoint saves the WHOLE panel on a
    debounce, so refusing the request over one bad row would lose the five
    good ones beside it.

    A TAB is deliberately not in this list and would fail it: whitespace is
    collapsed first, so "a\tb" becomes the perfectly storable "a b". The
    control-character guard is for the ones `str.split()` does not eat.
    """
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": bad, "annual_fee_cents": 9999},
        {"pro_name": "ASCAP", "annual_fee_cents": 40000},
    ]}, user=_User(2), db=db)
    rows = [r[0] for r in db.execute(text(
        "SELECT pro_name FROM pro_licenses WHERE venue_id = 20")).fetchall()]
    assert rows == ["ASCAP"], rows


def test_the_license_list_is_capped(db, seed_entities):
    """The save endpoint creates a row for any name it is given, so an
    uncapped list is a table anybody with a session can grow."""
    from backend.routes import venues as vr
    many = [{"pro_name": f"Permit {i}"} for i in range(60)]
    vr.save_pro_licenses(20, {"licenses": many}, user=_User(2), db=db)
    n = db.execute(text(
        "SELECT COUNT(*) FROM pro_licenses WHERE venue_id = 20")).scalar()
    assert n == vr._MAX_PRO_LICENSES, n


def test_an_added_license_can_hold_a_file_and_the_name_never_reaches_the_path(
        db, seed_entities, tmp_path, monkeypatch):
    """The reason `pro_name` was whitelisted at all was that it was
    interpolated into the filename. It is not any more -- `_pro_file_slug`
    strips to `[a-z0-9]` -- which is what lets a venue name a license
    anything it likes."""
    from backend.routes import venues as vr
    monkeypatch.chdir(tmp_path)
    _attached(db, pro="Joe's ../ Permit!", path=None, fee=None, number=None)

    class _F:
        filename = "scan.pdf"

        class file:
            @staticmethod
            def read():
                return b"%PDF-1.4 hello"

    out = vr.upload_pro_license(20, "Joe's ../ Permit!", file=_F(),
                                user=_User(2), db=db)
    path = out["file_path"]
    assert path.startswith("/app/static/uploads/venue/20/pro_licenses/")
    base = path.rsplit("/", 1)[1]
    assert base.startswith("joespermit_"), base
    assert ".." not in base and "'" not in base and " " not in base
    # And it landed on the venue's own row rather than a second one.
    rows = [r[0] for r in db.execute(text(
        "SELECT pro_name FROM pro_licenses WHERE venue_id = 20 "
        "  AND license_file_path IS NOT NULL")).fetchall()]
    assert rows == ["Joe's ../ Permit!"], rows


def test_a_license_this_venue_does_not_have_cannot_take_a_file(db, seed_entities):
    """The gate that replaced the whitelist: the four fixed PROs pass
    whether or not a row exists yet, because the panel draws those before
    anything is saved. Anything else has to be in the table, which is what
    stops a crafted name minting one."""
    from fastapi import HTTPException
    from backend.routes import venues as vr
    assert vr._resolve_pro_name(db, 20, "bmi") == "BMI"
    with pytest.raises(HTTPException) as e:
        vr._resolve_pro_name(db, 20, "Some other thing")
    assert e.value.status_code == 404


def test_the_panel_draws_a_delete_only_on_the_venues_own_rows():
    """A POSITION-ish property the server half cannot see: `is_custom` comes
    off `PRO_NAMES` on the server, and the row builder has to read it rather
    than drawing the control on everything."""
    js = _src('app/static/js/venue-pro-licensing.js')
    row = _js_body(js, "_rowHtml")
    assert "row.custom" in row, (
        "the remove-row control is drawn unconditionally, so a standard PRO "
        "offers a delete the server refuses")
    i = row.find("row.custom")
    j = row.find("data-pro-remove-row")
    assert 0 < i < j, (i, j)
    # The server's own half.
    vn = _strip_py_comments('backend/routes/venues.py')
    assert 'd["is_custom"]' in vn
    assert "is_fixed_pro(" in vn


def test_the_add_control_exists_and_is_not_a_prompt():
    """`gf-modals.js` has alert and confirm and no prompt, and the browser's
    own `prompt()` is not used anywhere in this tree."""
    html = _src('app/venue-create-gigs.html')
    for el in ("proAddLicenseBtn", "proAddLicenseForm", "proAddLicenseName",
               "proAddLicenseSave", "proAddLicenseCancel",
               "proAddLicenseError", "proLicenseRows"):
        assert el in html, el
    assert "+ Add License" in html
    js = _src('app/static/js/venue-pro-licensing.js')
    assert "prompt(" not in js
    # The rows go in their OWN container, because a re-render replaces its
    # whole innerHTML and the column headings must survive it.
    assert "getElementById('proLicenseRows')" in js
    head = html[html.find('<div class="pro-license-head">'):]
    assert head.find("</div>") < head.find('id="proLicenseRows"'), (
        "the heading row is inside the container that gets rebuilt")


def test_a_license_name_never_reaches_an_inline_handler():
    """An apostrophe in a venue's own name would close the handler's string
    mid-attribute: `_esc` turns `'` into `&#39;`, which the HTML parser
    hands straight back to the JS parser as a bare quote. So every row
    control is reached by delegation."""
    js = _src('app/static/js/venue-pro-licensing.js')
    js_nc = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    assert "onclick=" not in js_nc, "an inline handler is back in a row"
    deleg = _js_body(js, "_delegate")
    for attr in ("data-pro-upload", "data-pro-remove-file", "data-pro-remove-row"):
        assert attr in deleg, attr
    assert "addEventListener('click'" in deleg


def test_two_added_licenses_cannot_share_one_element_id():
    """Two rows answering one `getElementById` is a row whose boxes write
    into its neighbour's."""
    js = _src('app/static/js/venue-pro-licensing.js')
    key = _js_body(js, "_keyFor")
    assert "taken" in key and "while" in key, (
        "the collision suffix is gone, so two names that reduce alike "
        "collide")
    assert "[^a-z0-9]+" in key


# ══════════════════════════════════════════════════════════════════════════
# 12. the expiry reminder
#
# *"we could add a simple alert system, that the user can check for each
# row, send me an email and notification in the Activity Center, that this
# license is expiring, renew now. Default this setting as on, so the user is
# reminded that this license is expiring."*
#
# The switch is PER ROW and defaults ON, so an unticked box always means the
# venue unticked it. The claim is the rate limit and it cannot drift.
# ══════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("days,tier", [
    (365, None), (31, None), (30, "30"), (29, "30"), (8, "30"),
    (7, "7"), (1, "7"), (0, "expired"), (-1, "expired"),
    (-60, "expired"), (-61, None), (-4000, None),
])
def test_the_tier_is_the_tightest_threshold_crossed(days, tier):
    """Not an exact match on the day. An exact match is ONE TICK WIDE: a
    scheduler restart loses that notice outright and nothing ever says so,
    which is the mistake recorded against `send_availability_reminders`.
    Bounded below so the first sweep after a deploy does not mail every
    venue about every stale date it has ever typed."""
    assert pl.expiry_tier(days) == tier


@pytest.mark.parametrize("v,on", [
    (None, True), (1, True), ("1", True), (0, False), ("0", False),
    ("", True), ("nonsense", True),
])
def test_null_means_remind_me(v, on):
    """The column arrived with DEFAULT 1 because the owner asked for it on
    by default, so a row written by a path that does not name it must not
    read as *"they switched it off"*."""
    assert pl.alerts_on({"expiry_alerts": v}) is on


def test_the_switch_round_trips_and_absent_does_not_switch_it_off(db, seed_entities):
    """Absent means "not told", the same rule the annual fee follows -- a
    save from an older client must not untick every reminder."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "expiry_alerts": 0}]}, user=_User(2), db=db)
    assert db.execute(text("SELECT expiry_alerts FROM pro_licenses "
                           " WHERE venue_id = 20")).scalar() == 0
    # No key at all: left exactly as it was.
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "license_number": "A-2"}]}, user=_User(2), db=db)
    assert db.execute(text("SELECT expiry_alerts FROM pro_licenses "
                           " WHERE venue_id = 20")).scalar() == 0
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "expiry_alerts": 1}]}, user=_User(2), db=db)
    assert db.execute(text("SELECT expiry_alerts FROM pro_licenses "
                           " WHERE venue_id = 20")).scalar() == 1


def test_the_get_normalizes_the_switch_for_the_panel(db, seed_entities):
    from backend.routes import venues as vr
    db.execute(text("INSERT INTO pro_licenses (venue_id, pro_name, expiry_alerts) "
                    "VALUES (20, 'ASCAP', NULL)"))
    db.commit()
    out = vr.get_pro_licenses(20, user=_User(2), db=db)
    assert out["licenses"][0]["expiry_alerts"] == 1
    assert out["licenses"][0]["is_custom"] == 0
    assert out["fixed_pros"] == list(pl.PRO_NAMES)


def test_the_panel_reads_absent_as_ticked():
    """Both halves of one rule. The server normalizes, and the browser still
    has to, because an older payload has no such key -- and a box that
    arrives unticked is a reminder the venue never switched off."""
    js = _src('app/static/js/venue-pro-licensing.js')
    fill = _js_body(js, "_fill")
    assert "expiry_alerts === undefined" in fill
    assert "? true :" in fill or "true :" in fill
    row = _js_body(js, "_rowHtml")
    assert '_alerts" checked' in row, (
        "a new row draws unticked, so adding a license opts it out of the "
        "reminder the owner asked to have on by default")


# ══════════════════════════════════════════════════════════════════════════
# 13. which licenses artists help carry
#
# 2026-12-23, the owner: *"these user added licenses we can also include in
# the artist fee? User should be able to choose which licenses they take out
# of artist pay. some may just be for themselves to track, cost of doing
# business, etc...add a column with a checkbox, default is off."*
#
# The tick decides what the CALCULATOR adds up. It never changes what an act
# is paid on a night already priced -- `per_show_cents` reads the figure the
# venue stored, and a new suggestion is applied by pressing "Use calculated
# figure". That separation is the whole shape of this feature: one stored
# number, one money path.
# ══════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("v,on", [
    (None, False), (0, False), ("0", False), ("", False), ("nonsense", False),
    (1, True), ("1", True),
])
def test_absent_means_the_venue_carries_it(v, on):
    assert pl.recovered({"include_in_recovery": v}) is on


def test_the_two_defaults_are_opposite_on_purpose():
    """A reminder costs nobody anything, so it is opt-OUT. A figure that
    comes out of a musician's pay is opt-IN. The asymmetry is the decision,
    not an oversight -- which is why it is asserted rather than left to be
    read off two schema lines a hundred lines apart."""
    assert pl.alerts_on({}) is True
    assert pl.recovered({}) is False
    ddl = _src('backend/db.py')
    assert "expiry_alerts INTEGER DEFAULT 1" in ddl
    assert "include_in_recovery INTEGER DEFAULT 0" in ddl


def test_only_the_ticked_licenses_are_in_the_total(db, seed_entities):
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "annual_fee_cents": 80000,
         "include_in_recovery": 1},
        {"pro_name": "BMI", "annual_fee_cents": 60000,
         "include_in_recovery": 0},
        {"pro_name": "Jukebox license", "annual_fee_cents": 20000,
         "include_in_recovery": 1},
    ]}, user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 100000
    # Every fee is still ON the row -- it is a record of what the venue
    # pays, and unticking Recover is not the same as deleting the figure.
    fees = pl.fees_by_pro(db, 20)
    assert fees["BMI"] == 60000


def test_an_untouched_license_is_carried_by_the_venue(db, seed_entities):
    """The default, through the real save path: a venue that types a fee
    and nothing else has opted into nothing."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "annual_fee_cents": 80000}]},
        user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 0
    assert vr.get_pro_licenses(20, user=_User(2), db=db
                               )["licenses"][0]["include_in_recovery"] == 0
    # A NULL, which is what a row written by any path that does not name
    # the column carries. The GET has to normalize it, or the panel draws
    # a checkbox from `undefined` and the two sides disagree about a row
    # nobody has touched. A mutation deleting that line survives a test
    # that only ever looks at a row the save path wrote.
    db.execute(text("UPDATE pro_licenses SET include_in_recovery = NULL "
                    " WHERE venue_id = 20"))
    db.commit()
    got = vr.get_pro_licenses(20, user=_User(2), db=db)["licenses"][0]
    assert got["include_in_recovery"] == 0
    assert got["expiry_alerts"] == 1, (
        "the two normalizations must not have been written as one")


def test_the_tick_round_trips_and_absent_does_not_untick_it(db, seed_entities):
    """Absent means "not told", the same rule the fee and the reminder
    follow -- a save from a panel that could not find the box must not
    silently stop recovering."""
    from backend.routes import venues as vr
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "annual_fee_cents": 80000,
         "include_in_recovery": 1}]}, user=_User(2), db=db)
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "license_number": "A-9"}]},
        user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 80000
    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "include_in_recovery": 0}]},
        user=_User(2), db=db)
    assert pl.annual_total_cents(db, 20) == 0


def test_unticking_a_license_does_not_change_what_an_act_is_paid(db, seed_entities):
    """The important one. `pro_per_show_cents` is the figure the venue
    stored and the ONLY thing the money reads; the total above it is a
    calculator. A tick that reached the deduction would be a second money
    path, which is the shape this whole feature was designed to avoid --
    and it would silently re-price nights already contracted."""
    from backend.routes import venues as vr
    _recovering(db, per_show_cents=1400,
                fees=(("ASCAP", 80000), ("BMI", 60000)))
    before = pl.per_show_cents(db, 20)
    assert before == 1400

    vr.save_pro_licenses(20, {"licenses": [
        {"pro_name": "ASCAP", "include_in_recovery": 0},
        {"pro_name": "BMI", "include_in_recovery": 0},
    ]}, user=_User(2), db=db)

    assert pl.annual_total_cents(db, 20) == 0, "the calculator must move"
    assert pl.per_show_cents(db, 20) == 1400, (
        "unticking a license re-priced every future booking")
    s = pl.settings(db, 20)
    assert s["suggested_per_show_cents"] == 0
    assert s["per_show_cents"] == 1400
    assert s["active"] is True


def test_the_panel_sums_the_same_rows_the_server_does():
    """Two sums of one number. A row counted on one side and not the other
    has the panel suggest a figure the server will not."""
    js = _src('app/static/js/venue-pro-licensing.js')
    recalc = _js_body(js, "_recalc")
    assert "_recover'" in recalc or '_recover"' in recalc, (
        "the panel's total still adds up every row, ticked or not")
    i = recalc.find("_recover")
    j = recalc.find("_centsFromBox")
    assert 0 < i < j, (
        "the fee is added before the tick is consulted, so an unticked "
        "license is still in the total")
    assert "rc.checked" in recalc


def test_the_panel_sends_the_tick_it_drew():
    """A box the venue can tick that never reaches the server is the inert
    shape this repo has shipped before -- correct code, no effect, and the
    only symptom is a setting that will not stay set."""
    js = _src('app/static/js/venue-pro-licensing.js')
    save = _js_body(js, "_save")
    assert "include_in_recovery" in save, (
        "the Recover tick is drawn and never saved")
    assert "_recover'" in save or '_recover"' in save
    # Sent only when the box is really on screen, the same rule the fee
    # and the reminder follow: absent means "not told", so an older panel
    # cannot silently untick every license.
    assert "if (rc)" in save


def test_the_panel_reads_absent_as_unticked():
    """The opposite of the reminder box beside it, and for the opposite
    reason: an older payload must not silently start counting a license
    toward money that comes out of artist pay."""
    js = _src('app/static/js/venue-pro-licensing.js')
    fill = _js_body(js, "_fill")
    assert "!!lic.include_in_recovery" in fill
    row = _js_body(js, "_rowHtml")
    i = row.find("_recover")
    seg = row[i:i + 400]
    assert "checked" not in seg, (
        "a new row draws TICKED, so adding a license opts it into artist "
        "pay without anybody asking")


def test_the_calculator_says_which_licenses_it_counted():
    """A $0.00 total with the recovery switched on is the one state a venue
    would read as a fault, so the panel says why rather than leaving a bare
    zero under a heading that used to promise 'all PROs'."""
    html = _src('app/venue-create-gigs.html')
    assert "proRecoverCount" in html
    # Comments stripped: a CSS comment recording the measurement that put
    # this label on its own line on a phone quotes the OLD wording, and an
    # absence assertion run over raw text reads that as the live label.
    # Third shape of the same trap in this repo.
    live = re.sub(r"/\*.*?\*/", "", html, flags=re.S)
    live = re.sub(r"<!--.*?-->", "", live, flags=re.S)
    assert "all PROs" not in live, (
        "the heading still claims every PRO is in the total")
    # The presence half, or the stripper breaking makes this vacuous.
    assert "Annual fees you are recovering" in live
    js = _src('app/static/js/venue-pro-licensing.js')
    recalc = _js_body(js, "_recalc")
    assert "no licenses ticked above" in recalc
    assert "proRecoverCount" in recalc


def test_the_row_still_fits_at_the_breakpoint_it_claims():
    """The row gained an eighth cell, so the fixed tracks grew and the
    narrow layout has to start sooner. Measured in a browser rather than
    reasoned about -- there is no layout engine in this suite, so what is
    pinned here is that the two numbers agree with each other. It has moved
    twice: 1024 -> 1100 for the eighth cell, then 1100 -> 1210 when the
    number box went 176px -> 286px. Widening a track without moving this
    squeezes the ONE flexible column, which is the uploaded-license label
    and the only cell with nowhere else to go."""
    css = _src('app/venue-create-gigs.html')
    i = css.find(".pro-license-row {")
    rule = css[i:css.find("}", i)]
    cols = rule[rule.find("grid-template-columns:"):]
    cols = cols[:cols.find(";")].split(":", 1)[1]
    tracks = cols.split()
    # 8 tracks, written as 9 tokens because `minmax(0, 1fr)` has a space.
    assert len(tracks) == 9, tracks
    fixed = sum(int(t.rstrip("px")) for t in tracks if t.endswith("px"))
    gaps = 7 * 10
    # Read the breakpoint OUT of the sheet rather than restating it, so
    # widening a track and leaving the breakpoint where it was is what
    # fails -- which is the coupling, not either number on its own.
    import re as _re
    m = _re.search(r"@media \(max-width: (\d+)px\) \{\s*\n\s*\.pro-license-row", css)
    assert m, "the licensing panel's narrow layout has no breakpoint"
    bp = int(m.group(1))
    # The narrow layout, pinned as a shape: three full-width cells, two
    # pairs, then Upload spanning. A cell dropped from that list stops
    # spanning and silently pairs with whatever follows it -- which on the
    # last cell means Upload shares a line with nothing.
    nar = css[m.start():]
    nar = nar[:nar.find("\n}", nar.find(".pro-fld-lbl"))]
    for n in (1, 2, 3, 8):
        assert f".pro-license-row > :nth-child({n})" in nar, n
    for n in (4, 5, 6, 7):
        assert f".pro-license-row > :nth-child({n})" not in nar, (
            f"cell {n} spans the width, so the pairs below are broken")
    # The flexible column has to have real room at the narrowest width the
    # wide layout still applies to, or the uploaded-license label has
    # nowhere to go.
    assert fixed + gaps < (bp + 1) - 150, (fixed, gaps, bp)
    # And that label may WRAP now, which is what makes the margin enough.
    cell = _js_body(_src('app/static/js/venue-pro-licensing.js'), "_fileCell")
    assert "white-space: nowrap;\">&#128196;" not in cell, (
        "the uploaded-license label cannot wrap, so it spills into the "
        "column beside it at the narrowest desktop width")


# ── 14. the platform fee is on the night's pay, not on what is left ──────
#
# 2026-12-23, the owner, reading the first real booking that carried a
# deduction: *"fix the platform fee, this should be taken from entire gig
# pay, not less their license fees."*
#
# The deduction reduces `pay_amount` in `_create_booking_transaction`,
# which is what makes the payout, the charge, the 1099 and the door settle
# all follow from ONE number -- and it had carried the platform fee down
# with it. A $200 night with a $1 recovery billed $19.90 instead of $20.
# That is the wrong reading of what the deduction IS: an arrangement
# between the venue and the act about who carries a cost the venue already
# owed, not a discount on the booking.
#
# `gross_fee_cents(amount_cents, ..., basis_cents=)` is the split. The
# RATE (and the TIER) read `basis_cents`, the posted pay; `amount_cents`
# stays the money that moves, which is what `assert_profitable` reads,
# because the processor's cut comes out of what is really charged.
#
# THE SAFETY PROPERTY IS THE FIRST TEST: with no deduction the two are the
# same figure, so every booking in production except the ones carrying a
# recovery must be bit-for-bit unchanged.

_FEE_SETTINGS = {
    "platform_fee_tiers": "1000:10,2500:7.5,0:5",
    "platform_min_fee": "10",
    "platform_fee_split": "split",
    "platform_fee_venue_percent": "10",
    "platform_fee_artist_percent": "0",
}


@pytest.mark.parametrize("amount", [0, 100, 2500, 5000, 20000, 100000, 500000])
def test_a_booking_with_no_deduction_is_bit_for_bit_unchanged(amount):
    """Omitting `basis_cents` must leave the old answer exactly."""
    from backend.services import platform_fees as pf
    assert pf.gross_fee_cents(amount, _FEE_SETTINGS) == \
        pf.gross_fee_cents(amount, _FEE_SETTINGS, basis_cents=amount)


def test_the_rate_reads_the_posted_pay_and_not_the_net():
    """$200 night, $1 recovered: the fee is $20.00, not $19.90."""
    from backend.services import platform_fees as pf
    posted, deduction = 20000, 100
    net = posted - deduction
    assert pf.gross_fee_cents(net, _FEE_SETTINGS, basis_cents=posted) == 2000
    # and the old behavior is what it is NOT, or the test passes against
    # a basis_cents that is accepted and ignored
    assert pf.gross_fee_cents(net, _FEE_SETTINGS) == 1990


def test_the_tier_is_picked_from_the_posted_pay_too():
    """A recovery must not drop a night into a cheaper tier.

    The ladder steps at $1000 and $25. A $1000.00 night with anything
    recovered falls under $1000 on the net, and the rate would drop from
    10% to 7.5% -- a $25 difference from a $1 deduction. It is the same
    night; the tier is a fact about the booking."""
    from backend.services import platform_fees as pf
    posted, deduction = 100000, 100
    net = posted - deduction
    assert pf.gross_fee_cents(net, _FEE_SETTINGS, basis_cents=posted) == 10000
    assert pf.gross_fee_cents(net, _FEE_SETTINGS) < 10000


def test_the_cost_backstop_still_reads_the_money_that_moves():
    """`assert_profitable` must NOT be handed the gross.

    It solves for a fee that covers what the processor takes, and the
    processor takes its cut from what is really charged. Passing the
    posted pay to both would have it over-estimate its own costs. Proven
    by a configuration where the backstop is what sets the fee: a large
    deduction, so gross and net are far apart, and a zero rate so nothing
    but the backstop can move the number."""
    from backend.services import platform_fees as pf
    s = dict(_FEE_SETTINGS)
    s["platform_fee_tiers"] = ""
    # A rate low enough that the BACKSTOP is what sets the number in both
    # calls -- otherwise the two differ for an ordinary reason and the
    # comparison below is not about the backstop at all.
    s["platform_fee_venue_percent"] = "0.1"
    s["platform_fee_artist_percent"] = "0"
    s["platform_min_fee"] = "0"
    posted, net = 500000, 100000
    on_net = pf.gross_fee_cents(net, s, basis_cents=posted)
    on_gross_for_both = pf.gross_fee_cents(posted, s, basis_cents=posted)
    # STRICTLY less. The rate base is identical in both calls, so the only
    # thing that can differ is what `assert_profitable` was told is
    # moving. `<=` is satisfied by a version that hands it the gross, and
    # that mutation survived the first draft of this test.
    assert on_net < on_gross_for_both, (on_net, on_gross_for_both)
    # And the backstop really is what is setting the number here, or the
    # comparison above is about something else entirely.
    assert on_net > int(posted * 0.001), (on_net, int(posted * 0.001))


def test_the_booking_path_passes_the_posted_pay(db, seed_entities):
    """A source assertion on the CALL SITE, because the helper is tested
    directly above and deleting `basis_cents=` from the booking leaves
    every one of those green."""
    src = _src('backend/routes/gigs.py')
    tree = ast.parse(src)
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == "gross_fee_cents":
            calls.append(node)
    assert len(calls) >= 2, f"expected the booking and the recompute, got {len(calls)}"
    for c in calls:
        kw = {k.arg: k.value for k in c.keywords}
        assert "basis_cents" in kw, (
            "a gross_fee_cents call in routes/gigs.py prices the night on "
            "what is left after the license recovery; pass basis_cents")
        # PRESENT IS NOT ENOUGH. `basis_cents=amount_cents` is the bug
        # wearing the fix's keyword, and both mutations of exactly that
        # survived this test's first draft. The expression has to ADD
        # something -- the deduction being added back is the whole change.
        expr = kw["basis_cents"]
        assert isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add), (
            "basis_cents is passed but adds nothing back, so the fee is "
            "still priced on the net: " + ast.dump(expr)[:120])
        src_of = ast.unparse(expr)
        assert "pro" in src_of.lower() and "deduction" in src_of.lower(), src_of


def test_the_recompute_reads_the_snapshot_on_the_row():
    """The door settle reaches the fee THROUGH `_recompute_gig_fees`, and
    the only record of the deduction there is the child row's own
    `pro_license_deduction_cents` -- which is why that column is on the
    row and not merely in a tooltip. A recompute that selects the amount
    and not the snapshot cannot add it back."""
    src = _src('backend/routes/gigs.py')
    i = src.find("def _recompute_gig_fees")
    assert i > 0
    body = src[i:src.find("\ndef ", i + 10)]
    assert "pro_license_deduction_cents" in body, (
        "_recompute_gig_fees does not read the deduction snapshot, so a "
        "settled door deal is priced on the net")
    assert "basis_cents" in body


def test_the_self_pay_accrual_is_on_the_posted_pay_too():
    """A self-pay venue owes a fee for the booking tools. A percentage one
    would otherwise shrink because the venue recovered its own cost."""
    src = _src('backend/routes/gigs.py')
    i = src.find("self_pay_fee_cents(")
    assert i > 0, "the self-pay accrual has moved"
    seg = src[i:src.find(")", i) + 1]
    assert "_pro_deduction_cents" in seg, seg


# ── 15. the venue's own Total Paid hover says where the dollar went ──────
#
# 2026-12-24, the owner, from the venue Payments tab on an upcoming booked
# gig: *"the Total Paid hover text shows gig fee of $199. + $20 platform
# fee. but it should also show the licensing fee held back if venue user
# is doing that. it doesn't now."*
#
# Every sentence in that tooltip names the gig fee, and that figure is
# ALREADY net of the recovery -- `_create_booking_transaction` reduces
# `pay_amount` itself, which is the one-money-path design. So the
# breakdown added up and still did not explain itself: a night the venue
# had posted at $200 read back as $199 with nothing naming the dollar.
#
# THE FEED IS THE HALF THAT COULD NOT WORK. The deduction is stored on the
# artist_payout CHILD rows, and the rows this tab renders are the
# `venue_charge` PARENTS, whose own column is NULL. `slot_details` carries
# the per-slot figure already and is deliberately not the source: it is
# built from `gig_slots`, and a legacy single-slot gig keeps its act on
# `gigs.artist_id` with no slot rows at all, so that list is empty while
# the deduction is real.


def _parent_and_child(db, gig_id=620, parent_amount=19900, child_ded=100,
                      venue_id=20, artist_id=1):
    """One `venue_charge` parent with an `artist_payout` child carrying the
    deduction -- the shape `_create_booking_transaction` really writes.

    The gig row is real: `transactions.gig_id` is a FOREIGN KEY to `gigs`
    and `PRAGMA foreign_keys` is on, so a bare id is refused."""
    _gig(db, gig_id=gig_id, venue_id=venue_id, pay=parent_amount / 100.0)
    pid = db.execute(text(
        # `artist_payout_cents` is 0 on a parent and NOT NULL in the
        # fixture, exactly as `_create_booking_transaction` writes it.
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, "
        "  amount_cents, venue_charge_cents, artist_payout_cents, "
        "  commission_cents, status, transaction_type, created_at) "
        "VALUES (:g, 1, 1, :a, :vc, 0, 2000, 'scheduled', 'venue_charge', "
        "        '2027-01-01 00:00:00') RETURNING id"),
        {"g": gig_id, "a": parent_amount, "vc": parent_amount + 2000}
    ).scalar()
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "  amount_cents, artist_payout_cents, venue_charge_cents, "
        "  commission_cents, status, "
        "  transaction_type, parent_transaction_id, "
        "  pro_license_deduction_cents, created_at) "
        "VALUES (:g, 1, 1, :ar, :a, :a, 0, 0, 'scheduled', 'artist_payout', :p, "
        "        :d, '2027-01-01 00:00:00')"),
        {"g": gig_id, "ar": artist_id, "a": parent_amount, "p": pid,
         "d": child_ded})
    db.commit()
    return pid


def test_the_parent_row_is_stamped_with_what_the_night_recovered(db, seed_entities):
    """The figure has to travel from the children to the row the tab draws."""
    from backend.routes.stripe_connect import _enrich_venue_txns_with_pro_deduction
    pid = _parent_and_child(db)
    rows = [{"id": pid, "transaction_type": "venue_charge",
             "pro_license_deduction_cents": None}]
    _enrich_venue_txns_with_pro_deduction(db, rows)
    assert rows[0]["pro_deduction_cents"] == 100


def test_a_multi_slot_night_sums_every_act(db, seed_entities):
    """The parent charge covers the whole night, so the clause under it has
    to name the whole night's recovery."""
    from backend.routes.stripe_connect import _enrich_venue_txns_with_pro_deduction
    pid = _parent_and_child(db, gig_id=621, child_ded=100)
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "  amount_cents, artist_payout_cents, venue_charge_cents, "
        "  commission_cents, status, "
        "  transaction_type, parent_transaction_id, "
        "  pro_license_deduction_cents, created_at) "
        "VALUES (621, 1, 1, 2, 9900, 9900, 0, 0, 'scheduled', 'artist_payout', "
        "        :p, 75, '2027-01-01 00:00:00')"), {"p": pid})
    db.commit()
    rows = [{"id": pid, "transaction_type": "venue_charge",
             "pro_license_deduction_cents": None}]
    _enrich_venue_txns_with_pro_deduction(db, rows)
    assert rows[0]["pro_deduction_cents"] == 175


def test_a_cancelled_child_is_not_counted(db, seed_entities):
    """Scoped exactly as `_recompute_gig_fees` scopes its children, so the
    tooltip and the fee cannot disagree about what the night recovered."""
    from backend.routes.stripe_connect import _enrich_venue_txns_with_pro_deduction
    pid = _parent_and_child(db, gig_id=622, child_ded=100)
    db.execute(text(
        "INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id, "
        "  amount_cents, artist_payout_cents, venue_charge_cents, "
        "  commission_cents, status, "
        "  transaction_type, parent_transaction_id, "
        "  pro_license_deduction_cents, created_at) "
        "VALUES (622, 1, 1, 2, 9900, 9900, 0, 0, 'payment_cancelled', "
        "        'artist_payout', :p, 500, '2027-01-01 00:00:00')"), {"p": pid})
    db.commit()
    rows = [{"id": pid, "transaction_type": "venue_charge",
             "pro_license_deduction_cents": None}]
    _enrich_venue_txns_with_pro_deduction(db, rows)
    assert rows[0]["pro_deduction_cents"] == 100, (
        "a cancelled slot's recovery is counted, so the hover names more "
        "than the night really held back")


def test_a_free_trial_row_answers_from_its_own_column(db, seed_entities):
    """That row IS the record and has no children -- the 2026-08-21 audit
    policy. Reading only the children would leave every comped night's
    hover silent about a deduction it really carried."""
    from backend.routes.stripe_connect import _enrich_venue_txns_with_pro_deduction
    rows = [{"id": 9901, "transaction_type": "free_trial",
             "pro_license_deduction_cents": 250}]
    _enrich_venue_txns_with_pro_deduction(db, rows)
    assert rows[0]["pro_deduction_cents"] == 250


def test_a_night_with_no_recovery_is_a_plain_zero(db, seed_entities):
    """Not None, not absent: the browser multiplies this by nothing and
    tests it with `> 0`, and a missing key reads as NaN."""
    from backend.routes.stripe_connect import _enrich_venue_txns_with_pro_deduction
    pid = _parent_and_child(db, gig_id=623, child_ded=0)
    rows = [{"id": pid, "transaction_type": "venue_charge",
             "pro_license_deduction_cents": None}]
    _enrich_venue_txns_with_pro_deduction(db, rows)
    assert rows[0]["pro_deduction_cents"] == 0


def _enrich_try_blocks():
    """The `Try` statements directly in `get_venue_transactions`' body, each
    paired with the enrichment call it guards.

    Read out of the AST rather than by searching the text, because the
    property is STRUCTURAL and a text search cannot see it: a mutation
    that deleted the second `try` and left the bare call behind indented
    it into the FIRST one's `except` arm -- so the enrichment ran only
    when `slot_details` had already failed, and every "is the call there?"
    assertion stayed green. That mutant survived the first draft."""
    tree = ast.parse(_src('backend/routes/stripe_connect.py'))
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == "get_venue_transactions"), None)
    assert fn is not None, "get_venue_transactions has moved"
    out = {}
    for stmt in fn.body:                      # TOP LEVEL of the function only
        if not isinstance(stmt, ast.Try):
            continue
        for sub in ast.walk(stmt):
            if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name)
                    and sub.func.id.startswith("_enrich_venue_txns_")):
                out[sub.func.id] = stmt
    return out


def test_the_enrichment_is_wired_into_the_feed(db, seed_entities):
    """Every assertion above calls the helper directly, so deleting its one
    call from `get_venue_transactions` leaves them all green -- the
    `_resolve_booking_contact` trap."""
    blocks = _enrich_try_blocks()
    assert "_enrich_venue_txns_with_pro_deduction" in blocks, (
        "the feed never calls the enrichment unconditionally, so every row "
        "ships without the figure and the hover stays silent")


def test_the_two_enrichments_do_not_share_one_try(db, seed_entities):
    """Folded together, a failure in the new one would take `slot_details`
    with it -- and the per-slot breakdown is the more important of the
    two. They have to be SIBLING statements, not one nested in the
    other's handler."""
    blocks = _enrich_try_blocks()
    a = blocks.get("_enrich_venue_txns_with_slot_details")
    b = blocks.get("_enrich_venue_txns_with_pro_deduction")
    assert a is not None and b is not None, sorted(blocks)
    assert a is not b, (
        "the two enrichments share one try, so a failure in the new one "
        "costs the per-slot breakdown as well")


def _render_pro_clause(gig_fee, pro_deduction, raw_status="scheduled"):
    """Run the REAL clause out of `venue-stripe-payment.js` and hand back
    the sentence it appends.

    A source assertion cannot do this job and the first draft proved it:
    `"t.gig_fee + t.pro_deduction" in seg` passed against a mutant that
    deleted the clause's opening -- the expression still occurred further
    down the same sentence, so a PRESENCE check was satisfied by a second
    occurrence. What matters is the sentence that reaches the venue."""
    import subprocess
    src = _src('app/static/js/venue-stripe-payment.js')
    i = src.find("    if (t.pro_deduction > 0")
    assert i > 0, "the Total Paid tooltip says nothing about licensing"
    depth, end = 0, None
    for k in range(src.find("{", i), len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                end = k + 1
                break
    assert end, "the clause is unbalanced"
    clause = src[i:end]
    prog = (
        "var _amtTip = 'BASE.';\n"
        "var t = { gig_fee: %r, pro_deduction: %r, rawStatus: %r };\n"
        "%s\n"
        "console.log(_amtTip);\n" % (gig_fee, pro_deduction, raw_status, clause)
    )
    out = subprocess.run(["node", "-e", prog], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_the_hover_names_the_gross_the_share_and_the_net():
    """The venue remembers the figure it SET. A clause naming only the
    deduction leaves them doing the arithmetic that confused them -- and
    the reported reading is exactly that: *"shows gig fee of $199."*"""
    said = _render_pro_clause(199.00, 1.00)
    assert "$200.00" in said, ("the clause never names the gross the venue "
                               "posted: " + said)
    assert "$1.00" in said, "it never names the share: " + said
    assert "$199.00" in said, "it never names what the act gets: " + said
    # And in that order, because the sentence has to read as arithmetic.
    assert said.index("$200.00") < said.index("$1.00") < said.index("$199.00"), said


def test_the_clause_says_the_platform_fee_is_on_the_gross():
    """The 2026-12-23 carve-out, stated rather than left to be inferred:
    the deduction is not a discount on the booking, so a $200 night stays
    a $200 night to the fee. Without this line the venue reads a $20 fee
    beside a $199 gig fee and has no way to tell it is not a mistake."""
    said = _render_pro_clause(199.00, 1.00)
    assert "full $200.00" in said, said


def test_a_night_with_no_recovery_says_nothing_about_licensing():
    """A `$0.00 licensing` line invents a charge -- the same rule
    `pro_license.explain` follows by returning None."""
    assert _render_pro_clause(200.00, 0) == "BASE."


def test_the_clause_is_absent_from_a_cancelled_row():
    """There the gig fee is not owed at all, only the platform fee is, so
    the clause would describe a deduction from money that is not moving."""
    assert _render_pro_clause(199.00, 1.00, "payment_cancelled") == "BASE."


def test_the_clause_stays_off_a_cancelled_row():
    """There the gig fee is not owed at all -- only the platform fee is --
    so a licensing clause would describe a deduction from money that is
    not moving."""
    src = _src('app/static/js/venue-stripe-payment.js')
    i = src.find("t.pro_deduction > 0")
    assert i > 0
    cond = src[i:src.find("{", i)]
    assert "payment_cancelled" in cond, cond


def test_the_row_carries_the_figure_the_tooltip_reads():
    """A perfect sentence reading an absent field renders `$NaN`. The
    mapper has to put `pro_deduction` on the row."""
    src = _src('app/static/js/venue-stripe-payment.js')
    assert re.search(r"pro_deduction:\s*\(parseInt\(t\.pro_deduction_cents",
                     src), "the feed's figure never reaches the row object"


def test_the_payments_tab_cache_buster_moved():
    """A correct tooltip in a file no browser re-fetches is an inert fix."""
    html = _src('app/venue-create-gigs.html')
    m = re.search(r"venue-stripe-payment\.js\?v=(\d+)", html)
    assert m, "the Payments script is unversioned"
    assert int(m.group(1)) >= 35, m.group(1)
