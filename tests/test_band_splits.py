"""Paying the band: the self-pay status and the per-gig split ledger.

2026-11-17, the owner, on gigs the venue pays itself: *"Status should be user
assignable so they can keep track if the venue paid them or not"*, and on the
splits: *"give the band manager an easy way to calculate and track payments to
band members after payment has been made. None of this is required, just a
tool for them."*

No money moves through any of this, which is exactly why the arithmetic has to
be right: the tool's only job is to be trusted.
"""
import pathlib
import re

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import band_splits as bs
from backend.routes import stripe_connect as sc
from tests.conftest import create_real_table

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _code_only(src: str) -> str:
    """`src` with every comment and docstring removed.

    A `"x" not in source` assertion that skips this step is asserting about
    prose, and in this repo that mistake has now shipped three times.
    """
    import ast
    import io
    import tokenize
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            continue
        out.append(tok)
    stripped = tokenize.untokenize(out)
    tree = ast.parse(stripped)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc is not None:
                docs.add(doc)
    for doc in docs:
        stripped = stripped.replace(doc, "")
    return stripped

MGR = type("U", (), {"id": 910, "is_admin": "false", "email": "mgr@x.test"})()
MATE = type("U", (), {"id": 911, "is_admin": "false", "email": "mate@x.test"})()
OUTSIDER = type("U", (), {"id": 912, "is_admin": "false",
                          "email": "nope@x.test"})()

ARTIST = 401
VENUE = 402
GIG = 403          # a Venue Pays night
FS_GIG = 404       # a full-service night


@pytest.fixture
def seeded(db):
    # constraints=True for the real PRIMARY KEY: these tables are addressed
    # by row id (a roster line, a split line), and `create_real_table`
    # otherwise drops the key, leaving every id NULL -- which no endpoint
    # could then find again.
    create_real_table(db, "artist_band_members", "gig_band_splits",
                      "artist_gig_payment_status", constraints=True)
    for uid, first in ((910, "Dana"), (911, "Sam"), (912, "Outsider")):
        db.execute(text("INSERT OR IGNORE INTO users (id, first_name, "
                        "last_name, email, password_hash, is_admin) VALUES "
                        "(:u, :f, 'Player', :e, 'x', 'false')"),
                   {"u": uid, "f": first, "e": f"{first.lower()}@x.test"})
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (:a, 910, 'The Ledger')"), {"a": ARTIST})
    db.execute(text("""INSERT OR IGNORE INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('artist', :a, 911, 'member', 910)"""), {"a": ARTIST})
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (:v, 910, 'The Room')"), {"v": VENUE})
    for gid, when in ((GIG, "2026-11-10"), (FS_GIG, "2026-11-11")):
        db.execute(text("""INSERT OR IGNORE INTO gigs
                    (id, venue_id, date, status, pay, artist_id)
                    VALUES (:g, :v, :d, 'booked', 300, :a)"""),
                   {"g": gid, "v": VENUE, "d": when, "a": ARTIST})
    # The Venue Pays night: override row plus the history row that
    # `billing_mode.mode_at` actually reads.
    db.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended, billing_mode)
            VALUES (:v, 1, 'self_pay')"""), {"v": VENUE})
    from backend.services.billing_mode import record_change, SELF_PAY
    import datetime as dt
    record_change(db, VENUE, SELF_PAY, source="test",
                  when=dt.datetime(2026, 1, 1))
    # Its audit transaction, exactly as `_create_booking_transaction` writes
    # one: the gig pay in BOTH money columns, the fee as the venue charge.
    db.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             payment_method_type, transaction_type, status)
            VALUES (:g, :a, 910, 910, 30000, 1000, 30000, 1000,
                    'self_pay', 'self_pay_fee', 'fee_accrued')"""),
        {"g": GIG, "a": ARTIST})
    db.commit()
    return db


def _rows(db, gig_id=GIG):
    return db.execute(text(
        """SELECT name, percent, amount_cents, paid, paid_date, sort_order
             FROM gig_band_splits WHERE artist_id = :a AND gig_id = :g
            ORDER BY sort_order"""), {"a": ARTIST, "g": gig_id}).mappings().all()


# ── the gig showing up at all ─────────────────────────────────────────────

def test_a_venue_pays_gig_reaches_earnings_history(seeded):
    """The bug underneath the whole request: the row was written and then
    filtered out by both the type list and the status list, so a Venue Pays
    gig was invisible to the artist -- no row, no money, no record it
    happened."""
    out = sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)
    assert len(out) == 1, out
    row = out[0]
    assert row["transaction_type"] == "self_pay_fee"
    assert row["status"] == "fee_accrued"


def test_the_figures_need_no_special_casing(seeded):
    """Gig Pay is the pay, Platform Fee is zero, Total Paid is the whole fee
    -- which falls out of the row as written, because a self-pay booking puts
    the gig pay in `amount_cents` AND `artist_payout_cents`. The owner:
    *"Gig Pay, Platform Fee (should be $0), Total Paid"*."""
    row = sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)[0]
    gig_pay = row["amount_cents"]
    total_paid = row["artist_payout_cents"]
    assert gig_pay == 30000
    assert total_paid == 30000
    # The page computes platform_fee as gig_fee - artist_payout.
    assert gig_pay - total_paid == 0


def test_the_row_says_gigsfill_is_not_paying(seeded):
    row = sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)[0]
    assert row["self_paid"] is True
    assert row["payer"] == "self_pay"
    assert row["tracked_status"] == "pending", "the default the owner asked for"


def test_a_full_service_row_carries_no_assignable_status(seeded):
    """For a gig GigsFill pays, the transaction row is the truth."""
    seeded.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 910, 910, 30000, 30000, 30000, 0,
                    'artist_payout', 'paid')"""),
        {"g": FS_GIG, "a": ARTIST})
    seeded.commit()
    rows = {r["gig_id"]: r for r in
            sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)}
    assert rows[FS_GIG]["self_paid"] is False
    assert "tracked_status" not in rows[FS_GIG]


# ── the status the artist assigns ─────────────────────────────────────────

def test_pending_is_the_default_and_paid_sticks(seeded):
    assert bs.get_payment_statuses(
        artist_id=ARTIST, user=MGR, db=seeded)["statuses"] == {}
    out = bs.set_payment_status(artist_id=ARTIST, gig_id=GIG,
                                data={"status": "paid"}, user=MGR, db=seeded)
    assert out["status"] == "paid"
    assert bs.get_payment_statuses(
        artist_id=ARTIST, user=MGR, db=seeded)["statuses"] == {str(GIG): "paid"}
    row = sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)[0]
    assert row["tracked_status"] == "paid", "and Earnings History shows it"


def test_it_can_be_put_back_to_pending(seeded):
    bs.set_payment_status(artist_id=ARTIST, gig_id=GIG,
                          data={"status": "paid"}, user=MGR, db=seeded)
    bs.set_payment_status(artist_id=ARTIST, gig_id=GIG,
                          data={"status": "pending"}, user=MGR, db=seeded)
    assert bs.get_payment_statuses(
        artist_id=ARTIST, user=MGR, db=seeded
    )["statuses"] == {str(GIG): "pending"}
    assert seeded.execute(text(
        """SELECT COUNT(*) FROM artist_gig_payment_status
            WHERE artist_id = :a AND gig_id = :g"""),
        {"a": ARTIST, "g": GIG}).scalar() == 1, "one row, updated in place"


def test_a_gig_gigsfill_pays_refuses_an_assigned_status(seeded):
    """Letting it through would put a contradiction inside the band's own
    records -- the one thing a ledger must not contain.

    Staged the way production stages it: the night carries the payout row
    `_create_booking_transaction` writes for a full-service booking. Until
    2026-12-01 this test staged it by DELETING the venue's arrangement rows
    from under a gig whose transaction row still said `self_pay_fee` -- which
    is not a full-service gig at all. It is the forgotten-arrangement state
    that produced the bug this gate now avoids, and asserting a 409 on it was
    pinning the bug (the same mistake `test_review_gate.py` made with
    `date('now')`).
    """
    seeded.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 910, 910, 30000, 31000, 29000, 2000,
                    'artist_payout', 'scheduled')"""),
        {"g": FS_GIG, "a": ARTIST})
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        bs.set_payment_status(artist_id=ARTIST, gig_id=FS_GIG,
                              data={"status": "paid"}, user=MGR, db=seeded)
    assert e.value.status_code == 409
    assert "GigsFill pays you" in str(e.value.detail)


def test_a_gig_with_nothing_recorded_falls_back_to_the_arrangement(seeded):
    """No transaction row means nothing has been recorded about the money, so
    the venue's arrangement is the only answer there is -- and it fails
    CLOSED, to full service."""
    seeded.execute(text("DELETE FROM venue_payment_overrides "
                        "WHERE venue_id = :v"), {"v": VENUE})
    seeded.execute(text("DELETE FROM venue_billing_mode_history "
                        "WHERE venue_id = :v"), {"v": VENUE})
    seeded.commit()
    assert bs.gigsfill_is_paying(seeded, FS_GIG, ARTIST) is True
    with pytest.raises(HTTPException) as e:
        bs.set_payment_status(artist_id=ARTIST, gig_id=FS_GIG,
                              data={"status": "paid"}, user=MGR, db=seeded)
    assert e.value.status_code == 409


def test_the_payer_check_fails_closed(seeded):
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no such table: venue_payment_overrides")
    assert bs.gigsfill_is_paying(_Broken(), GIG) is True, (
        "a check that cannot read the database has not proved the venue is "
        "the payer")


def test_a_bad_status_is_refused(seeded):
    with pytest.raises(HTTPException) as e:
        bs.set_payment_status(artist_id=ARTIST, gig_id=GIG,
                              data={"status": "whenever"}, user=MGR, db=seeded)
    assert e.value.status_code == 400


def test_another_bands_gig_is_not_reachable(seeded):
    seeded.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (409, 912, 'Someone Else')"))
    seeded.execute(text("""INSERT OR IGNORE INTO gigs
                (id, venue_id, date, status, pay, artist_id)
                VALUES (999, :v, '2026-11-12', 'booked', 500, 409)"""),
                   {"v": VENUE})
    seeded.commit()
    with pytest.raises(HTTPException) as e:
        bs.set_payment_status(artist_id=ARTIST, gig_id=999,
                              data={"status": "paid"}, user=MGR, db=seeded)
    assert e.value.status_code == 404


def test_an_outsider_cannot_read_the_ledger(seeded):
    with pytest.raises(HTTPException) as e:
        bs.get_payment_statuses(artist_id=ARTIST, user=OUTSIDER, db=seeded)
    assert e.value.status_code == 403


def test_a_bandmate_can_keep_it(seeded):
    """Deliberately NOT owner-only. This is the band's shared notebook, and a
    co-manager is exactly who it is for -- unlike the payout account, which
    decides where real money lands."""
    assert bs.set_payment_status(artist_id=ARTIST, gig_id=GIG,
                                 data={"status": "paid"}, user=MATE,
                                 db=seeded)["ok"] is True


# ── the roster ────────────────────────────────────────────────────────────

def test_the_roster_seeds_itself_from_the_account(seeded):
    """*"Band Members should auto show all the members"* -- and the account's
    Users tab already is the band."""
    out = bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    names = sorted(m["name"] for m in out["members"])
    assert names == ["Dana Player", "Sam Player"], out["members"]
    assert all(m["payment_method"] == "venmo" for m in out["members"]), (
        "Venmo is the default the owner asked for")


def test_seeding_happens_once(seeded):
    bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    assert seeded.execute(text(
        "SELECT COUNT(*) FROM artist_band_members WHERE artist_id = :a"),
        {"a": ARTIST}).scalar() == 2


def test_a_band_that_removed_everyone_is_not_re_seeded(seeded):
    """Seeding runs on an EMPTY roster, and removing a member only
    deactivates them -- so it runs again, and has to recognize the rows
    already there. Without that, every read after a clear-out doubles the
    table and resurrects people the band deliberately took off."""
    members = bs.list_band_members(artist_id=ARTIST, user=MGR,
                                   db=seeded)["members"]
    for m in members:
        bs.remove_band_member(artist_id=ARTIST, member_id=m["id"], user=MGR,
                              db=seeded)
    again = bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    assert again["members"] == [], (
        "they were removed on purpose; seeding must not bring them back")
    assert seeded.execute(text(
        "SELECT COUNT(*) FROM artist_band_members WHERE artist_id = :a"),
        {"a": ARTIST}).scalar() == 2, "and no duplicate rows were added"


def test_removing_a_member_keeps_the_history(seeded):
    """Past gigs' lines point at the row, and the record of who was paid in
    March has to survive a line-up change."""
    mid = bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"][0]["id"]
    bs.remove_band_member(artist_id=ARTIST, member_id=mid, user=MGR, db=seeded)
    assert all(m["id"] != mid for m in bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"])
    assert seeded.execute(text(
        "SELECT is_active FROM artist_band_members WHERE id = :i"),
        {"i": mid}).scalar() == 0, "deactivated, not deleted"


def test_starting_a_split_lays_out_an_even_share(seeded):
    """*"5 members should default to 20% for each member, then auto calculate
    the Pay Field using the gig Pay and the percentage"* -- here, two members
    on a $300 night."""
    out = bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert out["gig_pay_cents"] == 30000
    assert len(out["rows"]) == 2
    assert [r["percent"] for r in out["rows"]] == [50.0, 50.0]
    assert [r["amount_cents"] for r in out["rows"]] == [15000, 15000]
    assert out["total_cents"] == 30000
    assert out["total_percent"] == 100.0


def test_the_dollars_always_total_the_gig_pay(seeded):
    """Three ways of $100 is 33.34 / 33.33 / 33.33. Dropping the remainder
    would make the tool quietly wrong by a cent, which is the one thing a
    ledger cannot be."""
    assert bs._even_split(10000, 3) == [3334, 3333, 3333]
    assert sum(bs._even_split(10000, 3)) == 10000
    assert sum(bs._even_split(30000, 7)) == 30000
    assert bs._even_split(0, 4) == [0, 0, 0, 0]
    assert bs._even_split(500, 0) == []


def test_starting_twice_does_not_overwrite_what_was_entered(seeded):
    """The lines may already carry paid dates somebody typed by hand.

    Asserts the row COUNT as well: the laying-out step inserts rather than
    replaces, so a second pass that was not short-circuited would leave the
    original lines intact and simply duplicate the band underneath them --
    which a check on row 0 alone cannot see."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["paid"] = 1
    rows[0]["paid_date"] = "2026-11-12"
    rows[0]["percent"] = 70
    rows[0]["amount_cents"] = None
    rows[1]["percent"] = 30
    rows[1]["amount_cents"] = None
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    again = bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert len(again["rows"]) == 2, "no second copy of the band"
    assert again["rows"][0]["paid"] == 1
    assert str(again["rows"][0]["paid_date"]) == "2026-11-12"
    assert [r["percent"] for r in again["rows"]] == [70.0, 30.0], (
        "and the shares that were edited are not reset to even")
    assert again["total_cents"] == 30000


def test_looking_at_a_gig_writes_nothing(seeded):
    bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert _rows(seeded) == []


def test_a_percentage_edit_moves_the_money(seeded):
    """*"These should be editable per gig here too"* -- 70/30 of $300."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["percent"] = 70
    rows[0]["amount_cents"] = None
    rows[1]["percent"] = 30
    rows[1]["amount_cents"] = None
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    assert [r["amount_cents"] for r in out["rows"]] == [21000, 9000]
    assert out["total_cents"] == 30000


def test_a_split_that_does_not_add_up_is_saved_and_reported(seeded):
    """A working scratchpad: a manager halfway through a night's splits has
    to be able to walk away. The mismatch comes back for the page to show
    rather than blocking the save."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["percent"] = 10
    rows[0]["amount_cents"] = None
    rows[1]["percent"] = 10
    rows[1]["amount_cents"] = None
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    assert out["total_percent"] == 20.0
    assert out["total_cents"] == 6000
    assert len(_rows(seeded)) == 2, "saved all the same"


def test_the_browser_cannot_invent_money(seeded):
    """The amount is clamped to the server's own pay figure. A page that
    rounds is fine; a page that claims $9,000,000 is not."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["amount_cents"] = 900000000
    rows[0]["percent"] = 50
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    assert out["rows"][0]["amount_cents"] == 30000, "the gig pay, no more"


def test_a_percentage_outside_the_range_is_pulled_back(seeded):
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["percent"] = 500
    rows[1]["percent"] = -20
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    assert [r["percent"] for r in out["rows"]] == [100.0, 0.0]


def test_an_extra_line_can_be_added_for_one_night(seeded):
    """*"depending on gig, may need to add new member to pay"* -- a line with
    no roster member behind it."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows.append({"member_id": None, "name": "Sub Drummer", "percent": 20,
                 "payment_method": "venmo", "payment_handle": "@sub"})
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    assert len(out["rows"]) == 3
    sub = out["rows"][2]
    assert sub["name"] == "Sub Drummer"
    assert sub["amount_cents"] == 6000
    # And they are on the band list now, with the gig line pointing at them.
    assert sub["member_id"], "a one-off line still joins the band list"
    assert any(m["name"] == "Sub Drummer" for m in bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"])


def test_a_line_can_be_dropped_for_a_duo_night(seeded):
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                         data={"rows": [dict(rows[0], percent=100,
                                             amount_cents=None)]},
                         user=MGR, db=seeded)
    assert len(out["rows"]) == 1
    assert out["rows"][0]["amount_cents"] == 30000


def test_the_paid_flag_and_date_are_kept(seeded):
    """*"a Paid Date field... then finally a 'Paid' button"*."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["paid"] = True
    rows[0]["paid_date"] = "2026-11-11"
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    assert out["rows"][0]["paid"] == 1
    assert str(out["rows"][0]["paid_date"]) == "2026-11-11"
    assert out["rows"][1]["paid"] == 0


def test_a_handle_typed_on_a_gig_line_is_remembered(seeded):
    """The point of the roster: typed once, pre-filled on every later gig."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["payment_handle"] = "@dana-pays"
    rows[0]["payment_method"] = "venmo"
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    roster = bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    mine = [m for m in roster["members"] if m["id"] == rows[0]["member_id"]][0]
    assert mine["payment_handle"] == "@dana-pays"


def test_clearing_one_field_does_not_wipe_the_other(seeded):
    """Only filled values overwrite.

    Both fields are set first and then ONE is cleared, because clearing the
    last filled field skips the roster write altogether -- so a test that
    blanks everything proves nothing about which values survive."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["payment_method"] = "other"
    rows[0]["payment_method_other"] = "Zelle"
    rows[0]["payment_handle"] = "dana@x.test"
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)

    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["payment_method_other"] = ""        # cleared for this one night
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    mine = [m for m in bs.list_band_members(artist_id=ARTIST, user=MGR,
                                            db=seeded)["members"]
            if m["id"] == rows[0]["member_id"]][0]
    assert mine["payment_handle"] == "dana@x.test", "the handle is untouched"
    assert mine["payment_method_other"] == "Zelle", (
        "and what the band knows about an Other method survives a night it "
        "was left blank")

    # The other direction: clear the handle, keep the method note.
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["payment_method_other"] = "Zelle"
    rows[0]["payment_handle"] = ""
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    mine = [m for m in bs.list_band_members(artist_id=ARTIST, user=MGR,
                                            db=seeded)["members"]
            if m["id"] == rows[0]["member_id"]][0]
    assert mine["payment_handle"] == "dana@x.test"


def test_splits_work_on_a_gig_gigsfill_pays_too(seeded):
    """The tool is not about who pays the band -- the manager still has to
    divide a GigsFill payout among five people."""
    seeded.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 910, 910, 40000, 40000, 40000, 0,
                    'artist_payout', 'paid')"""),
        {"g": FS_GIG, "a": ARTIST})
    seeded.commit()
    out = bs.start_splits(artist_id=ARTIST, gig_id=FS_GIG, user=MGR, db=seeded)
    assert out["gig_pay_cents"] == 40000
    assert out["total_cents"] == 40000


def test_the_split_is_divided_from_the_servers_own_pay_figure(seeded):
    """Never the browser's. The transaction row is preferred because it is
    what Earnings History shows -- including a door deal that settled higher
    than the booked figure."""
    seeded.execute(text("""UPDATE transactions
                             SET artist_payout_cents = 45000
                           WHERE gig_id = :g AND artist_id = :a"""),
                   {"g": GIG, "a": ARTIST})
    seeded.commit()
    out = bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert out["gig_pay_cents"] == 45000
    assert out["total_cents"] == 45000


def test_an_outsider_cannot_touch_the_splits(seeded):
    for call in (lambda: bs.get_splits(artist_id=ARTIST, gig_id=GIG,
                                       user=OUTSIDER, db=seeded),
                 lambda: bs.start_splits(artist_id=ARTIST, gig_id=GIG,
                                         user=OUTSIDER, db=seeded),
                 lambda: bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                                        data={"rows": []}, user=OUTSIDER,
                                        db=seeded)):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 403


def test_a_wild_number_of_lines_is_refused(seeded):
    with pytest.raises(HTTPException) as e:
        bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                       data={"rows": [{"name": f"n{i}"} for i in range(60)]},
                       user=MGR, db=seeded)
    assert e.value.status_code == 400


def test_rows_have_to_be_a_list(seeded):
    with pytest.raises(HTTPException) as e:
        bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": "all"},
                       user=MGR, db=seeded)
    assert e.value.status_code == 400


def test_junk_in_a_line_does_not_bring_the_save_down(seeded):
    out = bs.save_splits(
        artist_id=ARTIST, gig_id=GIG,
        data={"rows": [{"name": "Fine", "percent": "abc",
                        "amount_cents": "lots", "member_id": "x",
                        "paid_date": "whenever-ever"},
                       "not a row at all"]},
        user=MGR, db=seeded)
    assert len(out["rows"]) == 1
    assert out["rows"][0]["percent"] == 0.0
    assert out["rows"][0]["amount_cents"] == 0


# ── it must not look like GigsFill is paying ──────────────────────────────

def test_the_module_says_no_money_moves_through_it():
    """A reader of this code should not have to guess whether marking a line
    Paid sends a dollar."""
    src = pathlib.Path(ROOT, "backend/routes/band_splits.py").read_text()
    head = src[:src.index('"""', src.index('"""') + 3)]
    assert "No money moves" in head
    # And no payment rail is reached from here. Comments and docstrings
    # are stripped first: prose about a rail is not a rail, and a bare
    # `not in src` has now broken three times on a docstring quoting the
    # very thing it forbids (CLAUDE.md). This one broke on
    # `gigsfill_is_paying` naming `stripe_connect._attach_self_pay_status`
    # as the surface it must agree with.
    code = _code_only(src)
    assert "stripe" not in code.lower(), (
        "a payment rail is reached from band_splits.py")



def test_the_panel_runs_against_a_real_dom():
    """tests/js/band_splits_dom.js drives the real panel and the real
    earnings-table renderer: the dropdown, the two-way percent/dollar maths,
    the Paid button, and the running total that goes amber when the lines
    stop adding up."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/band_splits_dom.js"],
                         capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_panel_never_indexes_the_header_row():
    """`tbody tr` matches the header row too -- the selector engine does not
    care which section it sits in -- so a live recalc keyed on row 0 writes
    into the <th> row. The member lines carry their own class."""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    assert "tr.gf-split-row" in js
    assert not re.search(r"querySelectorAll\('tbody tr'\)", js)


def test_the_page_says_gigsfill_is_not_paying_anyone():
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    assert "GigsFill doesn’t send these payments" in js
    page = pathlib.Path(ROOT, "app/artist-book-gigs.html").read_text()
    assert "band-splits.js?v=" in page, "and the script is actually loaded"


# ── a one-off line joins the band list ────────────────────────────────────

def test_a_sideman_typed_on_a_gig_joins_the_band_list(seeded):
    """*"User needs ability to add other band members too, either initially
    or depending on gig"* -- so next month they are already there."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows.append({"member_id": None, "name": "Hired Horn", "percent": 10,
                 "payment_method": "cashapp", "payment_handle": "$horn"})
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                         user=MGR, db=seeded)
    roster = bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    horn = [m for m in roster["members"] if m["name"] == "Hired Horn"]
    assert horn, [m["name"] for m in roster["members"]]
    assert horn[0]["payment_method"] == "cashapp"
    assert horn[0]["payment_handle"] == "$horn"
    assert horn[0]["user_id"] is None, "no GigsFill account, and that is fine"
    # And the gig line now points at them, so editing the handle later moves
    # with the person rather than orphaning.
    assert out["rows"][2]["member_id"] == horn[0]["id"]


def test_the_same_sideman_twice_is_one_person(seeded):
    """Matched on name, because adding the same sub to two gigs must not grow
    the band list every time."""
    for gig in (GIG, FS_GIG):
        bs.save_splits(artist_id=ARTIST, gig_id=gig,
                       data={"rows": [{"member_id": None, "name": "Hired Horn",
                                       "percent": 100}]},
                       user=MGR, db=seeded)
    names = [m["name"] for m in bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"]]
    assert names.count("Hired Horn") == 1, names


def test_a_nameless_line_creates_nobody(seeded):
    """A blank line the manager has not filled in yet is not a band member."""
    before = len(bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"])
    bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                   data={"rows": [{"member_id": None, "name": "",
                                   "percent": 0}]},
                   user=MGR, db=seeded)
    after = bs.list_band_members(artist_id=ARTIST, user=MGR, db=seeded)
    assert len(after["members"]) == before
    assert all(m["name"] != "Band member" for m in after["members"])


def test_a_forgotten_member_can_be_added_again(seeded):
    """Removing them deactivates the row; typing the name again should give
    them a usable line rather than resurrecting a hidden one."""
    mid = bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"][0]["id"]
    name = [m for m in bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"]
        if m["id"] == mid][0]["name"]
    bs.remove_band_member(artist_id=ARTIST, member_id=mid, user=MGR, db=seeded)
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                         data={"rows": [{"member_id": None, "name": name,
                                         "percent": 100}]},
                         user=MGR, db=seeded)
    assert out["rows"][0]["member_id"] != mid, "a fresh, active row"
    assert any(m["name"] == name for m in bs.list_band_members(
        artist_id=ARTIST, user=MGR, db=seeded)["members"])


def test_the_picker_offers_the_band_list(seeded):
    """The roster endpoints have a caller: + Add Member offers the people
    already on file before asking for a new name."""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    fn = js[js.index("addRow: async function"):]
    fn = fn[:fn.index("_blankRow: function")]
    assert "/band-members" in fn
    assert "onGig[r.member_id]" in fn, (
        "somebody already on tonight's split is not offered twice")
    assert "api._blankRow(gigId)" in fn, (
        "and a dead band-members call still leaves a blank line to type into")


def test_the_venue_name_opens_in_a_new_tab():
    """2026-11-17, the owner: *"Earnings History, clicking on Venue name,
    opens public venue page, but make this open in a new tab."* Following it
    in place loses the sort, the filter and the page number of a list people
    read down. `rel="noopener"` comes with it, as it does everywhere else
    that opens a tab."""
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    link = js[js.index("venue-profile.html?venue_id="):]
    link = link[:link.index("</a>")]
    assert 'target="_blank"' in link
    assert 'rel="noopener"' in link


def test_the_splits_columns_are_locked():
    """*"lock all of these columns, I don't like that they move depending on
    what user clicks."* Automatic table layout sizes each column from its
    widest content, so a box appearing under "Other" -- or a tick appearing
    on the Paid button -- re-flowed the row."""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    table = js[js.index("<div style=\"overflow-x:auto;\">"):]
    table = table[:table.index("</tr></thead><tbody>")]
    assert "table-layout:fixed" in table
    assert table.count("<col style=") == 8, "one declared width per column"
    # The two shifting controls are pinned, not merely padded.
    assert "width:100%;box-sizing:border-box;text-align:center;" in js, (
        "the Paid button keeps one width whether or not it carries a tick")
    assert "display:flex;gap:4px;align-items:center;" in js, (
        "and the Other box shares the method cell instead of adding a line "
        "beneath it, so the row height holds as well")


# ── tips ──────────────────────────────────────────────────────────────────
#
# 2026-11-17, the owner: *"Users need another field next to Total Paid for
# Tips. So in upper left we have 'Band Splits - $5.00 to divide' make this
# line have it all: $5.00 + Text Field (example text say 'Tips', force
# numerals only, auto fill cents as they type) = $5.00 Total Payout"*.

def test_tips_start_at_nothing(seeded):
    out = bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert out["tips_cents"] == 0
    assert out["divide_cents"] == out["gig_pay_cents"] == 30000


def test_tips_are_divided_with_the_pay(seeded):
    """A band splits the tip jar the same way it splits the fee, so the
    percentages apply to the sum."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    for r in rows:
        r["amount_cents"] = None            # derive from the percentages
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                         data={"rows": rows, "tips_cents": 5000},
                         user=MGR, db=seeded)
    assert out["tips_cents"] == 5000
    assert out["divide_cents"] == 35000
    assert [r["amount_cents"] for r in out["rows"]] == [17500, 17500]
    assert out["total_cents"] == 35000


def test_an_even_split_covers_pay_plus_tips(seeded):
    bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                   data={"rows": [], "tips_cents": 1000}, user=MGR, db=seeded)
    out = bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert out["divide_cents"] == 31000
    assert out["total_cents"] == 31000, "the laid-out lines total the payout"


def test_tips_survive_a_save_that_does_not_mention_them(seeded):
    """The page sends rows on every keystroke-commit; a payload without a
    tips figure must not wipe the one somebody entered."""
    bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                   data={"rows": [], "tips_cents": 2500}, user=MGR, db=seeded)
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                         data={"rows": [{"name": "Dana", "percent": 100}]},
                         user=MGR, db=seeded)
    assert out["tips_cents"] == 2500
    assert out["rows"][0]["amount_cents"] == 32500, "pay plus tips"


def test_tips_are_cleared_by_sending_zero(seeded):
    bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                   data={"rows": [], "tips_cents": 2500}, user=MGR, db=seeded)
    out = bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                         data={"rows": [], "tips_cents": 0}, user=MGR,
                         db=seeded)
    assert out["tips_cents"] == 0


def test_junk_tips_are_nothing_and_silly_tips_are_capped(seeded):
    for sent, want in (("abc", 0), (-500, 0), (None, 0),
                       (99_999_999_99, bs.TIPS_CAP_CENTS)):
        out = bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                             data={"rows": [], "tips_cents": sent},
                             user=MGR, db=seeded)
        if sent is None:
            continue            # omitted entirely: the previous value stands
        assert out["tips_cents"] == want, sent


def test_tips_do_not_touch_the_payment_status(seeded):
    """They share a row because both are the act's notes about one gig's
    money, but they are independent."""
    bs.set_payment_status(artist_id=ARTIST, gig_id=GIG,
                          data={"status": "paid"}, user=MGR, db=seeded)
    bs.save_splits(artist_id=ARTIST, gig_id=GIG,
                   data={"rows": [], "tips_cents": 4200}, user=MGR, db=seeded)
    assert bs.get_payment_statuses(
        artist_id=ARTIST, user=MGR, db=seeded)["statuses"] == {str(GIG): "paid"}
    assert bs._tips_cents(seeded, ARTIST, GIG) == 4200


def test_tips_can_be_kept_on_a_gig_gigsfill_pays(seeded):
    """A status cannot be assigned there, but tips can: the band still took
    them and still has to split them."""
    seeded.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 910, 910, 40000, 40000, 40000, 0,
                    'artist_payout', 'paid')"""),
        {"g": FS_GIG, "a": ARTIST})
    seeded.commit()
    out = bs.save_splits(artist_id=ARTIST, gig_id=FS_GIG,
                         data={"rows": [{"name": "Dana", "percent": 100}],
                               "tips_cents": 1500},
                         user=MGR, db=seeded)
    assert out["divide_cents"] == 41500
    assert out["rows"][0]["amount_cents"] == 41500


def test_the_browser_cannot_invent_money_with_tips_either(seeded):
    """An amount is still clamped -- to pay plus tips now, not to the pay."""
    out = bs.save_splits(
        artist_id=ARTIST, gig_id=GIG,
        data={"rows": [{"name": "Dana", "percent": 50,
                        "amount_cents": 900000000}],
              "tips_cents": 1000},
        user=MGR, db=seeded)
    assert out["rows"][0]["amount_cents"] == 31000


# ── the panel's own shape ─────────────────────────────────────────────────

def test_the_heading_carries_the_whole_sum():
    """*"make this line have it all: $5.00 + Tips = $5.00 Total Payout"*."""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    head = js[js.index("h += '<div style=\"display:flex;justify-content:space-between"):]
    head = head[:head.index("splitsTotals-")]
    assert "splitsTips-" in head and "placeholder=\"Tips\"" in head
    assert "inputmode=\"numeric\"" in head, "numerals only"
    assert "Total Payout" in head
    assert "splitsDivide-" in head, "and the sum updates as tips are typed"


def test_the_warning_names_the_figure_to_reach():
    """*"the text 'doesn't add up yet', change to 'Must add up to $5'"*."""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    fn = js[js.index("function _totalsLine"):]
    fn = fn[:fn.index("\n  }")]
    assert "must add up to ' + _money(_divide(st))" in fn
    # The old wording survives only in the comment that quotes the owner
    # asking for it to change; it must not reach the page.
    code = re.sub(r"//.*", "", js)
    assert "add up yet" not in code


def test_every_field_locks_in_on_enter_or_blur():
    """*"make everything lock in with Enter key or clicking to another
    place."* One helper, so no field can be built without it."""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    fn = js[js.index("function _lock(gigId)"):]
    fn = fn[:fn.index("\n  }")]
    assert "Enter" in fn and "this.blur()" in fn
    assert "bandSplits.commit(" in fn
    # Every input in the table is built with it, and so is the tips box.
    assert js.count("_lock(gigId)") >= 7
    commit = js[js.index("commit: function (gigId)"):]
    commit = commit[:commit.index("\n    },")]
    assert "!st.dirty" in commit, (
        "a blur with nothing changed must not fire a save on every tab press")
    assert "api.save(gigId, true)" in commit, "quiet, so focus is not stolen"


def test_the_pay_box_masks_its_own_decimal():
    """*"Pay can be 6 digits, auto put decimals in and force only 2 digits
    after decimal."*"""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    fn = js[js.index("pay: function (gigId, idx, el)"):]
    fn = fn[:fn.index("\n    },")]
    assert ".replace(/[^0-9]/g, '')" in fn, "numerals only"
    assert ".slice(0, 6)" in fn, "six digits"
    assert "(cents / 100).toFixed(2)" in fn, "always two decimal places"
    assert "_percentFromAmount(st, idx)" in fn
    assert "field === 'amount'" not in js, (
        "and there is no second, unmasked way to type the same figure")


def test_the_narrow_columns_went_to_pays_with():
    """*"% field can be just 3 digits wide. Pay can be 6 digits... Doing this
    gives us more room for Pays With field."*"""
    js = pathlib.Path(ROOT, "app/static/js/band-splits.js").read_text()
    cols = js[js.index("h += '<colgroup>'"):]
    cols = cols[:cols.index("</colgroup>")]
    assert 'width:54px"' in cols, "% — three digits"
    assert 'width:80px"' in cols, "Pay — six digits and a decimal point"
    assert 'width:26%"' in cols, "Pays With got the room"
    # And the method select shrinks only when it is sharing the cell.
    assert "'0 0 84px' : '1 1 auto'" in js, (
        "just enough for 'Cash App' beside the Which? box")


def test_the_splits_control_is_capitalised():
    """*"Band splits button (capitalize both words)"* -- and it is a real
    button in its own column now rather than a link under Status."""
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    assert ">Band Splits</button>" in js
    assert "Band splits" not in js


# ── the Band Splits column ────────────────────────────────────────────────

def test_a_gig_is_paid_out_only_when_every_line_is_ticked(seeded):
    """2026-11-17, the owner: *"if user clicks the Paid button on all the
    band members lines, then this gig has been paid out, so the Band Split
    column would change to Paid."* One member still owed is still pending --
    the honest reading, and the useful one."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert bs.splits_states(seeded, ARTIST) == {GIG: "pending"}

    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    rows[0]["paid"] = 1
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    assert bs.splits_states(seeded, ARTIST) == {GIG: "pending"}, (
        "one of two ticked is not paid out")

    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    for r in rows:
        r["paid"] = 1
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    assert bs.splits_states(seeded, ARTIST) == {GIG: "paid"}


def test_a_gig_with_no_lines_is_not_in_the_states(seeded):
    """Nothing split yet reads as Pending from its absence, which is its
    default -- rather than claiming a paid-out gig with no lines."""
    assert bs.splits_states(seeded, ARTIST) == {}


def test_the_states_do_not_leak_between_acts(seeded):
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (411, 912, 'Someone Else')"))
    seeded.commit()
    assert bs.splits_states(seeded, 411) == {}


def test_the_states_fail_quiet(seeded):
    """A ledger that cannot be read should leave the column saying Pending,
    not take the whole Earnings History down with it."""
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no such table: gig_band_splits")
    assert bs.splits_states(_Broken(), ARTIST) == {}


def test_earnings_history_carries_the_split_state(seeded):
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    row = sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)[0]
    assert row["splits_state"] == "pending"
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                         db=seeded)["rows"]
    for r in rows:
        r["paid"] = 1
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    row = sc.get_artist_transactions(artist_id=ARTIST, user=MGR, db=seeded)[0]
    assert row["splits_state"] == "paid"


def test_the_splits_moved_out_of_the_status_dropdown():
    """They have a column of their own now, so the dropdown is two states
    again. One way in beats two."""
    js = pathlib.Path(ROOT, "app/static/js/artist-stripe-payment.js").read_text()
    cell = js[js.index("} else if (t.self_paid) {"):]
    cell = cell[:cell.index("} else {")]
    assert 'value="splits"' not in cell
    assert "Calculate Band Splits" not in re.sub(r"//.*", "", cell)
    # And the panel's own row still spans the whole table.
    assert 'colspan="8"' in js


# ── the handle carries over to every gig ──────────────────────────────────
#
# 2026-11-19, the owner: *"if I choose Venmo and enter a handle for a band
# member, this should carry over to all the other gigs and prefill, then i
# don't have to always type it in... the most recent entry should take
# precedence for future gigs. it looks like it works on some gigs but not
# all? not sure why. gig on 8-23 doesn't autofill John Carta, but the gig on
# 7-13 and ones before it do..."*
#
# Two of the three halves were already built: `start_splits` prefills a new
# gig from the roster, and `save_splits` writes a typed handle BACK to the
# roster. The gap was a gig whose lines were laid out BEFORE the handle
# existed — those rows hold NULL, nothing revisited them, and the box was
# blank forever. The reported pattern was chronological; the data was not.


def _handle(db, gig_id, name="Dana Player"):
    out = bs.get_splits(artist_id=ARTIST, gig_id=gig_id, user=MGR, db=db)
    for r in out["rows"]:
        if r["name"] == name:
            return r["payment_handle"]
    return "NO SUCH ROW"


def test_a_gig_laid_out_before_the_handle_existed_still_shows_it(seeded):
    """The actual report. Lay out a gig's lines with no handle known, then
    teach the roster the handle, then reopen the old gig."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    assert _handle(seeded, GIG) is None, "precondition: nothing known yet"

    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '@dana'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()

    assert _handle(seeded, GIG) == "@dana", (
        "the gig saved before the handle existed is the one that stayed blank")


def test_a_stored_handle_is_never_overwritten_by_the_roster(seeded):
    """The snapshot invariant: changing a handle today must not rewrite what
    was paid in March. Only a BLANK is filled — a blank is a gap, not a
    record of anything."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE gig_band_splits SET payment_handle = '@old-one'
                            WHERE artist_id = :a AND gig_id = :g
                              AND name = 'Dana Player'"""),
                   {"a": ARTIST, "g": GIG})
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '@brand-new'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()
    assert _handle(seeded, GIG) == "@old-one", "history was rewritten"


def test_a_paid_line_with_no_handle_is_still_filled(seeded):
    """A blank on a paid line is a gap too — it records nothing, so showing
    the known handle cannot contradict anything."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE gig_band_splits SET paid = 1
                            WHERE artist_id = :a AND gig_id = :g"""),
                   {"a": ARTIST, "g": GIG})
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '@dana'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()
    assert _handle(seeded, GIG) == "@dana"


def test_the_method_travels_with_the_handle_it_belongs_to(seeded):
    """A Venmo @name shown under a "Cash App" label is worse than a blank."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '$dana', payment_method = 'cashapp'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()
    out = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    row = next(r for r in out["rows"] if r["name"] == "Dana Player")
    assert row["payment_handle"] == "$dana"
    assert row["payment_method"] == "cashapp"


def test_the_fill_does_not_cross_between_acts(seeded):
    """Another act's roster must never supply a handle here, even on an
    identical name."""
    seeded.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                        "VALUES (409, 911, 'Other Act')"))
    seeded.execute(text("""INSERT INTO artist_band_members
                (artist_id, name, payment_method, payment_handle, sort_order,
                 is_active)
                VALUES (409, 'Dana Player', 'venmo', '@wrong-act', 0, 1)"""))
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.commit()
    assert _handle(seeded, GIG) is None, "a handle leaked from another act"


def test_a_line_with_no_roster_match_is_left_alone(seeded):
    """A one-off sideman typed straight onto a gig line has nothing to fill
    from, and must not pick up somebody else's handle."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '@dana'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.execute(text("""INSERT INTO gig_band_splits
                (artist_id, gig_id, member_id, name, payment_method, percent,
                 amount_cents, paid, sort_order)
                VALUES (:a, :g, NULL, 'Hired Horn', 'venmo', 0, 0, 0, 99)"""),
                   {"a": ARTIST, "g": GIG})
    seeded.commit()
    assert _handle(seeded, GIG, "Hired Horn") is None


def test_a_line_matches_the_roster_by_name_when_it_has_no_member_id(seeded):
    """`member_id` is authoritative, but a line typed before it was matched
    to anybody still has a name, and the roster is keyed on that elsewhere
    in this module too."""
    seeded.execute(text("""INSERT INTO artist_band_members
                (artist_id, name, payment_method, payment_handle, sort_order,
                 is_active)
                VALUES (:a, 'Hired Horn', 'venmo', '@horn', 9, 1)"""),
                   {"a": ARTIST})
    seeded.execute(text("""INSERT INTO gig_band_splits
                (artist_id, gig_id, member_id, name, payment_method, percent,
                 amount_cents, paid, sort_order)
                VALUES (:a, :g, NULL, 'hired horn', 'venmo', 0, 0, 0, 99)"""),
                   {"a": ARTIST, "g": GIG})
    seeded.commit()
    assert _handle(seeded, GIG, "hired horn") == "@horn", (
        "the name fallback should be case-insensitive, as it is in save_splits")


def test_an_inactive_member_does_not_supply_a_handle(seeded):
    """Somebody removed from the band is not the current answer to "where
    does their money go"."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '@dana', is_active = 0
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()
    assert _handle(seeded, GIG) is None


def test_the_roster_still_learns_from_a_typed_line(seeded):
    """The half that already worked — "most recent entry takes precedence".
    Kept under test because the read-time fill now depends on it."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)["rows"]
    for r in rows:
        if r["name"] == "Dana Player":
            r["payment_handle"] = "@typed-on-the-gig"
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    learned = seeded.execute(text(
        """SELECT payment_handle FROM artist_band_members
            WHERE artist_id = :a AND name = 'Dana Player'"""),
        {"a": ARTIST}).scalar()
    assert learned == "@typed-on-the-gig"
    # ...and therefore every other gig now shows it.
    bs.start_splits(artist_id=ARTIST, gig_id=FS_GIG, user=MGR, db=seeded)
    assert _handle(seeded, FS_GIG) == "@typed-on-the-gig"


def test_a_later_entry_wins_over_an_earlier_one(seeded):
    """*"the most recent entry should take precedence for future gigs"* —
    last non-empty write wins."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    for handle in ("@first", "@second"):
        rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                             db=seeded)["rows"]
        for r in rows:
            if r["name"] == "Dana Player":
                r["payment_handle"] = handle
        bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                       user=MGR, db=seeded)
    assert seeded.execute(text(
        """SELECT payment_handle FROM artist_band_members
            WHERE artist_id = :a AND name = 'Dana Player'"""),
        {"a": ARTIST}).scalar() == "@second"


def test_clearing_a_line_for_one_night_does_not_wipe_the_roster(seeded):
    """Only filled values overwrite. Blanking a gig line is a note about
    that night, not a decision about the band."""
    # start_splits seeds the roster; an UPDATE before it matches nothing.
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = '@dana'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()
    rows = bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)["rows"]
    for r in rows:
        if r["name"] == "Dana Player":
            r["payment_handle"] = ""
    bs.save_splits(artist_id=ARTIST, gig_id=GIG, data={"rows": rows},
                   user=MGR, db=seeded)
    assert seeded.execute(text(
        """SELECT payment_handle FROM artist_band_members
            WHERE artist_id = :a AND name = 'Dana Player'"""),
        {"a": ARTIST}).scalar() == "@dana"


def test_the_fill_costs_no_query_when_every_line_has_a_handle(seeded):
    """The common case — an established band — must not pay for a roster
    read on every open."""
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE gig_band_splits SET payment_handle = '@x'
                            WHERE artist_id = :a AND gig_id = :g"""),
                   {"a": ARTIST, "g": GIG})
    seeded.commit()
    calls = []
    real = bs._roster
    bs._roster = lambda db, aid: (calls.append(aid), real(db, aid))[1]
    try:
        bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    finally:
        bs._roster = real
    assert calls == [], "the roster was read even though nothing was blank"


# ── the tips box ──────────────────────────────────────────────────────────

def test_the_tips_box_is_centered():
    """2026-11-19: *"center the example text 'tips' and also center the
    digits the user enters"*. One `text-align` covers both, since the
    placeholder and the value share it. It was `right`, which left the word
    sitting against the edge between the + and = signs."""
    js = (ROOT / "app" / "static" / "js" / "band-splits.js").read_text()
    i = js.index("splitsTips-")
    # To the end of THIS input only. A wider window reaches the totals line,
    # which is right-aligned on purpose — that is how the first version of
    # this assertion failed.
    box = js[i:js.index("oninput=", i)]
    assert "placeholder=\"Tips\"" in box
    assert "text-align:center;" in box
    assert "text-align:right;" not in box, "the tips box is right-aligned again"
    # And the totals line beside it is untouched.
    assert "text-align:right;min-width:230px;" in js


def test_the_member_id_link_survives_a_rename_in_the_roster(seeded):
    """`member_id` is the authoritative link, and the name is only a
    fallback. Nothing tested the difference until mutation pointed it out:
    deleting the id lookup changed nothing, because every test had the two
    agreeing.

    The case that needs it is a rename — somebody fixes a spelling on the
    roster, or the line was saved under a nickname. The handle must still
    reach the line it belongs to.
    """
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    mid = seeded.execute(text(
        """SELECT id FROM artist_band_members
            WHERE artist_id = :a AND name = 'Dana Player'"""),
        {"a": ARTIST}).scalar()
    seeded.execute(text("""UPDATE artist_band_members
                              SET name = 'Dana M. Player',
                                  payment_handle = '@dana'
                            WHERE id = :m"""), {"m": mid})
    seeded.commit()

    # The gig line still says the OLD name, so only member_id can match it.
    assert _handle(seeded, GIG, "Dana Player") == "@dana", (
        "the member_id link was not used; a rename broke the carry-over")


def test_a_roster_member_with_no_handle_changes_nothing_on_the_line(seeded):
    """When the roster has nothing to offer, the line must be left entirely
    alone — including its method.

    Mutation escape: filling unconditionally looked harmless because
    assigning None over None is invisible. It is not harmless, because the
    method is assigned in the same breath: a line the band had set to Cash
    App would silently flip to the roster's default Venmo while still
    showing no handle.
    """
    bs.start_splits(artist_id=ARTIST, gig_id=GIG, user=MGR, db=seeded)
    seeded.execute(text("""UPDATE gig_band_splits
                              SET payment_method = 'cashapp',
                                  payment_handle = NULL
                            WHERE artist_id = :a AND gig_id = :g
                              AND name = 'Dana Player'"""),
                   {"a": ARTIST, "g": GIG})
    # The roster knows the person but not where to pay them.
    seeded.execute(text("""UPDATE artist_band_members
                              SET payment_handle = NULL, payment_method = 'venmo'
                            WHERE artist_id = :a AND name = 'Dana Player'"""),
                   {"a": ARTIST})
    seeded.commit()

    row = next(r for r in bs.get_splits(artist_id=ARTIST, gig_id=GIG, user=MGR,
                                        db=seeded)["rows"]
               if r["name"] == "Dana Player")
    assert row["payment_handle"] is None
    assert row["payment_method"] == "cashapp", (
        "the line's own method was overwritten by a roster row that had "
        "nothing to give it")
