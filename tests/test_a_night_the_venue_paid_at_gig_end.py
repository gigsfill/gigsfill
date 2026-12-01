"""A gig the venue self-paid AT GIG END, read from the artist's side.

2026-12-01, found on the dive, and the sharper half of the morning's bug.
That one was a FREE TRIAL: the trial leaves no row in
`venue_billing_mode_history`, so once it ended `mode_at` called the night
full service and the gate refused the status the page had just offered.
`recorded_payer` fixed it by asking the transaction row instead.

This is the other shape, and the fix made it WORSE.
`payout_scheduler.convert_to_self_pay` retypes only the PARENT venue
charge to `self_pay_fee` -- and a parent carries `artist_id` NULL -- while
the `artist_payout` children keep their type and go to `suspended`, which
its own docstring calls *"the status this codebase already uses for 'no
money moves for this'"*. So the only row the ARTIST can see still says
`artist_payout`, and:

  * `recorded_payer` read that type as evidence of a payout and answered
    `full_service` for a night the venue paid directly -- at BOTH scopes,
    because precedence put full service first and a suspended child
    therefore outvoted the `self_pay_fee` parent it hangs from;
  * `gigsfill_is_paying` asks `recorded_payer` FIRST as of that morning,
    so it returned True and never reached the `mode_for_gig` fallback that
    had been getting this right;
  * and the Payments tab drew no dropdown, because it tested the type
    alone -- so the act could not record a payment the venue really made,
    on exactly the nights that control exists for.

`row_is_self_paid(transaction_type, status)` is the one copy of the rule
and both sides now call it. The fixture stages the ARRANGEMENT as well as
the rows: CLAUDE.md warns that staging "a gig GigsFill pays" by deleting
the arrangement rows from under a `self_pay_fee` row is staging the bug,
which two tests already did.
"""
import pytest
from sqlalchemy import text

from backend.services.billing_mode import (
    FULL_SERVICE, SELF_PAY, FREE_TRIAL, TXN_STATUSES_NO_MONEY,
    TXN_TYPES_GIGSFILL_PAID, TXN_TYPES_SELF_PAID, mode_for_gig,
    recorded_payer, row_is_self_paid)
from tests.conftest import create_real_table

A = 51
A2 = 53
V = 52
G = 7900

_COLS = ("id, gig_id, artist_id, transaction_type, status, "
         "parent_transaction_id, amount_cents, venue_charge_cents, "
         "artist_payout_cents, commission_cents")


@pytest.fixture
def world(db):
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash)
                       VALUES (51,'A','O','a@x.test','h'),
                              (52,'V','O','v@x.test','h'),
                              (53,'B','O','b@x.test','h')"""))
    db.execute(text("INSERT INTO artists (id,user_id,name) "
                    "VALUES (:a,51,'The Act'), (:b,53,'The Other Act')"),
               {"a": A, "b": A2})
    db.execute(text("""INSERT INTO venues (id,user_id,venue_name,city,state)
                       VALUES (:v,52,'The Room','Ventura','CA')"""), {"v": V})
    db.execute(text("""INSERT INTO gigs (id,venue_id,date,start_time,end_time,
                                         pay,status,artist_id)
                       VALUES (:g,:v,'2026-11-01','19:00','22:00',300,
                               'booked',:a)"""), {"g": G, "v": V, "a": A})
    # The arrangement, staged faithfully: a venue that self-pays HAS a
    # history row, and `mode_at` answers from it. Without it `mode_for_gig`
    # falls to its default and reports full service for reasons that have
    # nothing to do with what is under test.
    create_real_table(db, "venue_billing_mode_history", constraints=True)
    db.execute(text("""INSERT INTO venue_billing_mode_history
                          (venue_id, mode, changed_at, source)
                       VALUES (:v,'self_pay','2026-01-01 00:00:00','test')"""),
               {"v": V})
    db.commit()
    return db


def _converted(db, artist_id=A, child_status="suspended"):
    """Exactly what `convert_to_self_pay` leaves behind."""
    db.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9001,:g,NULL,'self_pay_fee','fee_accrued',NULL,
                3000,3000,0,3000)"""), {"g": G})
    db.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9002,:g,:a,'artist_payout',:st,9001,30000,0,30000,0)"""),
               {"g": G, "a": artist_id, "st": child_status})
    db.commit()


# ── the predicate, which is the one copy of the rule ────────────────────

def test_a_typed_self_pay_row_is_self_paid():
    for t in TXN_TYPES_SELF_PAID:
        assert row_is_self_paid(t, "fee_accrued") is True, t
        assert row_is_self_paid(t, None) is True, t


def test_a_payout_in_a_no_money_status_is_self_paid():
    """The half the type alone cannot express.

    The statuses are named as LITERALS, not iterated out of
    `TXN_STATUSES_NO_MONEY`. Iterating the constant asserts it against
    itself: a mutation shrinking the tuple to `("suspended",)` shrank this
    test with it and passed, which is the vacuous-test failure inverted
    from the bug.

    `suspended` is `convert_to_self_pay`'s marker, and it is the ONLY one:
    that function is the only thing in the codebase that means "the venue
    pays the act directly".
    """
    assert row_is_self_paid("artist_payout", "suspended") is True
    assert set(TXN_STATUSES_NO_MONEY) == {"suspended"}, (
        f"the no-money statuses changed to {TXN_STATUSES_NO_MONEY} -- every "
        f"reader of a payout row's status needs re-reading, not just this")


def test_a_cancelled_payment_is_not_the_venue_paying(world):
    """`payment_cancelled` was in that tuple for one commit, and the live
    data is what took it out.

    "No platform money moved" is true of a cancelled payout, so it looked
    like the same fact. It is not: a cancelled payment means NOBODY paid.
    The tuple feeds the Payments tab's LABEL as well as the gate, and
    `self_paid` overrides the status map there -- so four real rows
    (`artist_payout` / `single` at `payment_cancelled`) had their correct
    **Cancelled** turned into **Pending -- venue pays**, an assertion
    about who is paying on a night nobody is.
    """
    from backend.routes.stripe_connect import _attach_self_pay_status
    assert row_is_self_paid("artist_payout", "payment_cancelled") is False
    assert row_is_self_paid("single", "payment_cancelled") is False

    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9301,:g,:a,'artist_payout','payment_cancelled',NULL,
                30000,0,30000,0)"""), {"g": G, "a": A})
    world.commit()
    # It still reads FULL_SERVICE, which is the pre-existing fail-CLOSED
    # direction and must not change: `recorded_payer`'s docstring puts full
    # service first because "a row saying GigsFill paid is a payout that
    # may really have gone out, and the harm of believing it runs the safer
    # way". Refusing the act an editable status costs a manager nothing;
    # offering one invites a ledger that disagrees with the money. The
    # point of this test is that the LABEL and the gate both stay where
    # they were -- this change must move these four live rows not at all.
    assert recorded_payer(world, G, A) == FULL_SERVICE
    txns = [{"gig_id": G, "transaction_type": "artist_payout",
             "status": "payment_cancelled", "artist_id": A}]
    _attach_self_pay_status(world, txns, A)
    assert txns[0]["self_paid"] is False, (
        "the row would be relabelled 'Pending - venue pays' over its own "
        "'Cancelled'")


def test_a_live_payout_is_not():
    for st in ("scheduled", "paid", "transferred", "pending_transfer",
               "charge_retry", "transfer_failed"):
        assert row_is_self_paid("artist_payout", st) is False, st


def test_the_predicate_does_not_care_about_case_or_padding():
    assert row_is_self_paid(" ARTIST_PAYOUT ", " SUSPENDED ") is True
    assert row_is_self_paid("Self_Pay_Fee", None) is True


def test_an_unknown_type_is_not_self_paid():
    """Fail-closed: a type nobody has taught this rule about must not be
    read as "the venue paid", which would offer an editable status on a
    night GigsFill really did pay."""
    assert row_is_self_paid("refund", "suspended") is False
    assert row_is_self_paid(None, None) is False
    assert row_is_self_paid("", "suspended") is False


# ── the gig, as the three surfaces see it ───────────────────────────────

def test_the_recorded_payer_is_the_venue(world):
    _converted(world)
    assert recorded_payer(world, G) == SELF_PAY
    assert recorded_payer(world, G, A) == SELF_PAY, (
        "scoped to the act, the only visible row says `artist_payout` -- "
        "the `self_pay_fee` parent carries no artist_id")


def test_it_agrees_with_the_arrangement(world):
    """The whole point. `mode_for_gig` was already right here, via the
    `mode_at` fallback, so a disagreement means the record contradicts the
    arrangement -- the ledger-against-the-money failure the gate exists to
    prevent."""
    _converted(world)
    assert mode_for_gig(world, G) == SELF_PAY
    assert recorded_payer(world, G) == mode_for_gig(world, G)


def test_the_band_ledger_lets_the_act_record_it(world):
    """It asks `recorded_payer` first as of 2026-12-01, so it never
    reached the fallback that had been getting this right."""
    from backend.routes.band_splits import gigsfill_is_paying
    _converted(world)
    assert gigsfill_is_paying(world, G, A) is False
    assert gigsfill_is_paying(world, G) is False


def test_the_payments_tab_draws_the_dropdown(world):
    """The CONTROL half, through the real function. Gate and control must
    answer the same question -- that is the entire lesson of the morning's
    bug -- so this drives `_attach_self_pay_status`, not a copy of it."""
    from backend.routes.stripe_connect import _attach_self_pay_status
    _converted(world)
    txns = [{"gig_id": G, "transaction_type": "artist_payout",
             "status": "suspended", "artist_id": A}]
    _attach_self_pay_status(world, txns, A)
    assert txns[0]["self_paid"] is True, (
        "no dropdown on the one night the venue really did pay directly")
    assert txns[0]["payer"] == "self_pay"
    assert txns[0]["tracked_status"] == "pending"


def test_the_gate_and_the_control_cannot_disagree(world):
    """Asserted as an equality across every shape, because the two drifting
    apart is the bug class, not any one of its instances."""
    from backend.routes.band_splits import gigsfill_is_paying
    from backend.routes.stripe_connect import _attach_self_pay_status
    shapes = [("artist_payout", "suspended"),
              # not self-paid, but the two sides must still AGREE on it
              ("artist_payout", "payment_cancelled"),
              ("artist_payout", "paid"),
              ("artist_payout", "scheduled"),
              ("self_pay_fee", "fee_accrued"),
              ("free_trial", "free_trial"),
              ("single", "paid")]
    for t, st in shapes:
        world.execute(text("DELETE FROM transactions WHERE gig_id = :g"),
                      {"g": G})
        world.execute(text(f"""INSERT INTO transactions ({_COLS})
            VALUES (9100,:g,:a,:t,:st,NULL,30000,0,30000,0)"""),
                      {"g": G, "a": A, "t": t, "st": st})
        world.commit()
        txns = [{"gig_id": G, "transaction_type": t, "status": st,
                 "artist_id": A}]
        _attach_self_pay_status(world, txns, A)
        control_offers_it = bool(txns[0]["self_paid"])
        server_allows_it = not gigsfill_is_paying(world, G, A)
        assert control_offers_it == server_allows_it, (
            f"({t}, {st}): the page offers the dropdown "
            f"{control_offers_it} and the server allows writing to it "
            f"{server_allows_it}")


# ── the shapes this must not break ──────────────────────────────────────

def test_a_night_gigsfill_really_paid_still_reads_full_service(world):
    _converted(world, child_status="paid")
    assert recorded_payer(world, G) == FULL_SERVICE
    assert recorded_payer(world, G, A) == FULL_SERVICE


def test_a_free_trial_still_reads_free_trial(world):
    """Gig 759's shape: per-artist rows, no parent. The morning's fix, which
    this must not undo -- a trial re-labelled `self_pay` would bill a venue
    for a comped night."""
    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9201,:g,:a,'free_trial','free_trial',NULL,30000,0,30000,0)"""),
                  {"g": G, "a": A})
    world.commit()
    assert recorded_payer(world, G) == FREE_TRIAL
    assert recorded_payer(world, G, A) == FREE_TRIAL


def test_a_trial_outranks_a_suspended_payout(world):
    """A trial and a suspended payout on one gig: the trial is the more
    specific fact, and `billing_mode.disclosure` words the two differently
    -- a comped night must not be described as the venue paying."""
    _converted(world)
    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9202,:g,:a,'free_trial','free_trial',NULL,30000,0,30000,0)"""),
                  {"g": G, "a": A})
    world.commit()
    assert recorded_payer(world, G, A) == FREE_TRIAL


def test_a_live_payout_outranks_a_suspended_one(world):
    """Two acts, one suspended and one paid: money really moved on this
    gig, and the gig-wide answer must say so. Fail-CLOSED, as the
    docstring promises."""
    _converted(world)
    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9203,:g,:b,'artist_payout','paid',9001,30000,0,30000,0)"""),
                  {"g": G, "b": A2})
    world.commit()
    assert recorded_payer(world, G) == FULL_SERVICE
    # ...and each act still gets its own answer.
    assert recorded_payer(world, G, A) == SELF_PAY
    assert recorded_payer(world, G, A2) == FULL_SERVICE


def test_a_gig_with_no_rows_still_answers_nothing(world):
    assert recorded_payer(world, G) is None
    assert recorded_payer(world, G, A) is None


def test_the_statuses_are_declared_once(world):
    """A second copy of the no-money list is the drift this repo keeps
    finding -- the composed-HTML safe keys three times over."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    for rel in ("backend/routes/stripe_connect.py",
                "backend/routes/band_splits.py"):
        src = (root / rel).read_text()
        assert not re.search(r"""["']suspended["']\s*,\s*["']payment_cancelled["']""",
                             src), (
            f"{rel} spells out the no-money statuses instead of calling "
            f"`row_is_self_paid`")


def test_convert_to_self_pay_still_leaves_the_shape_this_assumes(world):
    """The premise, pinned. If that function ever retypes its children,
    every assertion above becomes vacuous and this says so instead."""
    import ast
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/payout_scheduler.py").read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if (isinstance(node, ast.FunctionDef)
                and node.name == "convert_to_self_pay"):
            body = ast.get_source_segment(src, node) or ""
            assert "transaction_type = 'self_pay_fee'" in body, (
                "the parent is no longer retyped")
            assert "status = 'suspended'" in body, (
                "the children are no longer suspended")
            assert "transaction_type = 'artist_payout'" in body, (
                "the children are retyped now, so the suspended-payout "
                "shape this file is about may no longer occur -- re-read it")
            return
    raise AssertionError("convert_to_self_pay is gone")


def test_the_payments_table_treats_a_suspended_row_as_terminal(world):
    """The symptom this bug actually produced on screen.

    `artist-stripe-payment.js` maps a status to a label and then, for a
    PAST row in a non-terminal status, overrides it with "Processing".
    `suspended` was in neither map, so a night the venue self-paid read
    *"Processing"* for ever -- which that file's own comment forbids in so
    many words: *"'Processing' would claim GigsFill is doing something
    with money it never touches."*

    The `self_paid` branch already skips the override, so this is
    belt-and-braces for a row the server fails to flag -- and it is the
    cheaper of the two guards to keep honest.
    """
    import pathlib
    import re
    js = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/artist-stripe-payment.js").read_text()
    i = js.index("var TERMINAL = {")
    block = js[i:js.index("}", i)]
    assert "suspended:1" in block.replace(" ", ""), (
        "a suspended payout is not terminal here, so a past one falls "
        "through to the lifecycle override and reads Processing")
    # And the override really is gated on that map, or the line above is
    # decoration.
    gate = js[js.index("skipLifecycleOverride"):]
    gate = gate[:gate.index("if (!skipLifecycleOverride)")]
    assert "TERMINAL[t.status]" in gate, (
        "the override no longer consults TERMINAL -- re-read what gates it")
    assert "t.self_paid" in gate, (
        "the server's own flag no longer skips the override either")


def test_the_control_names_the_predicate_it_calls(world):
    """The docstring said the rule *"lives in
    `billing_mode.TXN_TYPES_SELF_PAID`"* after it had stopped being a type
    list at all. A comment pointing at the wrong thing is how the next
    reader reintroduces the bug -- the same reason this repo greps a name
    before writing it into prose.
    """
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/stripe_connect.py").read_text()
    fn = src[src.index("def _attach_self_pay_status"):]
    doc = fn[:fn.index('"""', fn.index('"""') + 3)]
    assert "row_is_self_paid" in doc, (
        "the docstring does not name the predicate this function calls")
    assert "TXN_TYPES_SELF_PAID`, not here" not in doc, (
        "the docstring still describes a type list")


# ── ending a trial must not resurrect a self-pay conversion ─────────────

def _trial_end_restore_sql():
    """The trial-end restore statement, READ OUT OF `admin.py`.

    Not a copy. A copy would pass while the endpoint ran something else
    entirely -- which is how the first draft of these tests behaved: a
    mutation stripping the predicate from `admin.py` failed only the
    source-text assertion, because the behavioural tests were exercising
    their own transcription of the SQL.
    """
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/admin.py").read_text()
    i = src.index("Free trial ended \u2014 restored to queue")
    start = src.rindex("UPDATE transactions", 0, i)
    end = src.index('"""', i)
    return src[start:end]


def _run_trial_end_restore(db, venue_id):
    db.execute(text(_trial_end_restore_sql()),
               {"rs": "scheduled", "vid": venue_id})
    db.commit()


def test_ending_a_trial_leaves_a_self_pay_conversion_alone(world):
    """2026-12-01, found while double-checking the paths.

    `suspended` has exactly ONE writer -- `convert_to_self_pay` -- and
    ending a free trial restored EVERY suspended transaction of the venue
    to `scheduled`, unscoped by type or parent. Its comment says the
    intent is to re-queue rows the trial suspended, but nothing in the
    trial path writes that status, so the only thing an unscoped restore
    could hit is a self-pay conversion.

    The money is safe either way: the parent sits at `fee_accrued` and the
    defense-in-depth guard needs `charged`/`paid`/`transferred` before a
    transfer. What breaks is the RECORD -- `suspended` is the marker
    `row_is_self_paid` reads, so restoring it hands the artist's Payments
    tab back to "GigsFill is paying" on a night the venue already paid.

    Asserted at the SQL, because reaching the endpoint needs the whole
    override/history/booking cast, and the predicate is the entire fix.
    """
    _converted(world)
    assert recorded_payer(world, G, A) == SELF_PAY

    # The statement AS THE ENDPOINT RUNS IT, read out of admin.py.
    _run_trial_end_restore(world, V)

    assert world.execute(text(
        "SELECT status FROM transactions WHERE id = 9002")).scalar() == \
        "suspended", "the self-pay conversion was resurrected"
    assert recorded_payer(world, G, A) == SELF_PAY, (
        "the act is told GigsFill pays a night the venue already paid")


def test_the_restore_still_frees_a_payout_with_no_self_pay_parent(world):
    """The half a careless fix breaks: a suspended row that is NOT a
    self-pay child must still be released, or the predicate turns a narrow
    guard into a dead restore."""
    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9401,:g,NULL,'venue_charge','scheduled',NULL,
                30000,30000,0,0)"""), {"g": G})
    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9402,:g,:a,'artist_payout','suspended',9401,
                30000,0,30000,0)"""), {"g": G, "a": A})
    world.commit()
    _run_trial_end_restore(world, V)
    assert world.execute(text(
        "SELECT status FROM transactions WHERE id = 9402")).scalar() == \
        "scheduled", "an ordinary suspended payout was left stuck"


def test_a_parentless_suspended_row_is_still_restored(world):
    """`COALESCE(parent_transaction_id, 0)` is load-bearing: `NULL NOT IN
    (...)` is NULL in SQL, which is not true, so without the COALESCE a
    row with no parent would be silently skipped — and a historic
    suspended row from before the parent/child split has none."""
    world.execute(text(f"""INSERT INTO transactions ({_COLS})
        VALUES (9501,:g,:a,'artist_payout','suspended',NULL,
                30000,0,30000,0)"""), {"g": G, "a": A})
    world.commit()
    _run_trial_end_restore(world, V)
    assert world.execute(text(
        "SELECT status FROM transactions WHERE id = 9501")).scalar() == \
        "scheduled", "a parentless suspended row was skipped"


def test_the_endpoint_carries_that_predicate(world):
    """The behavioral tests above run the SQL; this pins that the endpoint
    is the thing running it, so the three cannot pass against a statement
    nobody executes."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/admin.py").read_text()
    i = src.index("Free trial ended — restored to queue")
    stmt = src[src.rindex("UPDATE transactions", 0, i):
               src.index('"""', i)]
    assert "self_pay_fee" in stmt, (
        "the trial-end restore is unscoped again, so it resurrects a "
        "self-pay conversion")
    assert "COALESCE(parent_transaction_id, 0)" in stmt, (
        "without the COALESCE, `NULL NOT IN (...)` skips every parentless "
        "suspended row")
