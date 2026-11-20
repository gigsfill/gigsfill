"""Three states on every pay figure: TBD, free, and a number.

2026-11-20, the owner, after a first pass that had folded zero in with
absent:

    *"i think 0 should be a legitimate value. maybe charity gig so both
    agree on 0 gig fee... TBD means artist knows no price set yet, or venue
    uses ticket system so nobody lnows until show is over and they count
    the door"*

and, on what TBD should then do:

    *"it should behave like any other pay. pay everywhere just says tbd
    instead of dollar amt. this is an understanding between venue and
    artists. aztec for example everyone knows uses ticjketing so no price
    set at booking."*

So the rule is:

    NULL -> "TBD"    no price set yet
    0    -> "$0.00"  a night both sides agreed is free
    >0   -> "$N.NN"  a figure

The two that must never be confused are the first two, because one is an
open question and the other is an agreement. `float(x or 0)` and
`Number(x) || 0` are the idioms that collapsed them, and they appear in
every money path in this codebase -- which is why the display side gets its
own resolvers (`flat_cents_or_none`, `rung_cents_or_none`) rather than
teaching the charge path about None.
"""
import pathlib
import re
import types

import pytest
from sqlalchemy import text

from backend.services import gig_pay as gp
from backend.services.email_dispatch import (format_pay_summary_with_sign,
                                             format_slot_pay_summary)

ROOT = pathlib.Path(__file__).resolve().parent.parent


# ── one word, two languages ───────────────────────────────────────────

def test_the_frontend_and_the_backend_use_the_same_word():
    """A venue reading "TBD" on the calendar and "Not set" in the email is
    two features. The JS copy is `window.GF_PAY_TBD` in api-globals.js."""
    js = (ROOT / "app/static/js/api-globals.js").read_text()
    m = re.search(r"var GF_PAY_TBD = '([^']+)'", js)
    assert m, "GF_PAY_TBD is gone from api-globals.js"
    assert m.group(1) == gp.PAY_TBD, (
        f"frontend says {m.group(1)!r}, backend says {gp.PAY_TBD!r}")


def test_TBD_carries_no_dollar_sign():
    """A gig with no figure has no amount. "$TBD" is a currency with a
    name, and `email_service.render_template` strips the "$" a template
    puts in front of it precisely so this stays true."""
    assert "$" not in gp.PAY_TBD


# ── the three states, at the backend formatter ────────────────────────

@pytest.mark.parametrize("row,fallback,expected", [
    ({"pay": 200}, None, "$200.00"),
    ({"pay": 200.5}, None, "$200.50"),
    # A charity night. The figure is zero and the zero is the answer.
    ({"pay": 0}, None, "$0.00"),
    ({"pay": 0.0}, None, "$0.00"),
    # Nothing set.
    ({"pay": None}, None, "TBD"),
    ({}, None, "TBD"),
    (None, None, "TBD"),
    # A fallback IS a figure, so it answers.
    ({"pay": None}, 150, "$150.00"),
    ({"pay": None}, 0, "$0.00"),
    # A door deal is not an unknown price, it is a known formula.
    ({"pay": None, "deal_type": "door",
      "guarantee_cents": 1000, "door_pct": 50}, None,
     "$10.00 guarantee + 50% of door"),
    # ...but a door slot with no terms at all states nothing either.
    ({"pay": None, "deal_type": "door",
      "guarantee_cents": 0, "door_pct": 0}, None, "TBD"),
])
def test_the_signed_formatter_answers_all_three(row, fallback, expected):
    assert format_pay_summary_with_sign(row, fallback) == expected


def test_the_unsigned_formatter_is_the_one_emails_use():
    """`format_slot_pay_summary` omits the "$" because every gig email
    template writes it: "${{pay}}". So it returns "200.00" -- and "TBD",
    which is the one return that must not read as money after a "$"."""
    assert format_slot_pay_summary({"pay": 200}) == "200.00"
    assert format_slot_pay_summary({"pay": 0}) == "0.00"
    assert format_slot_pay_summary({"pay": None}) == gp.PAY_TBD


def test_a_template_dollar_sign_is_eaten_by_TBD():
    """Nine templates write "${{pay}}" today and more will. Handling it in
    `render_template` rather than in them is the difference between one rule
    and an editing pass a new template can forget."""
    from backend.email_service import EmailService
    svc = EmailService.__new__(EmailService)
    body = '<td>${{pay}}</td> <td>{{pay}}</td> <td>${{total}}</td>'
    out = svc.render_template(body, {"pay": gp.PAY_TBD, "total": "50.00"})
    assert "$TBD" not in out, out
    assert out.count("TBD") == 2, out
    assert "$50.00" in out, "an unrelated figure must keep its sign"

    # And a real figure is untouched.
    out2 = svc.render_template(body, {"pay": "200.00", "total": "50.00"})
    assert "$200.00" in out2 and "TBD" not in out2, out2
    # Including a zero.
    out3 = svc.render_template(body, {"pay": "0.00", "total": "50.00"})
    assert "$0.00" in out3 and "TBD" not in out3, out3


def test_every_template_that_prints_pay_puts_the_sign_outside_it():
    """The strip above matches "${{pay}}" literally, so a template that
    writes the sign any other way ("$ {{pay}}", "{{pay}} USD") escapes it.
    Pinned so a new template cannot reintroduce "$TBD"."""
    tpl = (ROOT / "backend/email_templates.py").read_text()
    loose = re.findall(r"\$\s+\{\{pay\}\}", tpl)
    assert not loose, f"a space between $ and the placeholder: {loose}"
    # Every {{pay}} is immediately preceded by a "$" -- the convention
    # `format_slot_pay_summary` depends on, in both directions.
    for m in re.finditer(r"\{\{pay\}\}", tpl):
        assert tpl[m.start() - 1] == "$", (
            f"a bare {{{{pay}}}} at offset {m.start()}: "
            f"{tpl[m.start() - 40:m.start() + 10]!r}")


# ── the display-side resolvers ────────────────────────────────────────

def test_the_flat_resolver_tells_absent_from_free():
    assert gp.flat_cents_or_none({"pay": 200}) == 20000
    assert gp.flat_cents_or_none({"pay": 0}) == 0
    assert gp.flat_cents_or_none({"pay": None}) is None
    assert gp.flat_cents_or_none({}) is None
    # The slot wins over the gig, as everywhere else.
    assert gp.flat_cents_or_none({"pay": 200}, {"pay": 0}) == 0
    assert gp.flat_cents_or_none({"pay": 200}, {"pay": None}) == 20000


def test_base_pay_cents_still_answers_zero_because_charges_go_through_it():
    """The display resolvers exist so that `base_pay_cents` does NOT have to
    change. It ends in `float(flat or 0)` and must: a None out of here would
    reach a Stripe amount."""
    assert gp.base_pay_cents({"pay": None}, None) == 0
    assert gp.base_pay_cents({"pay": 0}, None) == 0


def test_a_venue_that_prices_one_lineup_and_nothing_else():
    """The narrow case that is squarely reachable: no Default Pay, no rate
    card, and the venue types a figure into one fee box. The gig then
    carries a partial ladder and no flat figure -- and the unpriced rungs
    used to resolve to $0.00, quoting "free" for three lineups whose price
    nobody had set."""
    gig = {"pay": None, "artist_type": "Live Band",
           "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_solo": None, "pay_duo": None, "pay_trio": None,
           "pay_full_band": 50000}

    assert gp.rung_cents_or_none(gig, "Full Band") == 50000
    assert gp.rung_cents_or_none(gig, "Solo") is None

    # With no artist to resolve against, one unpriced lineup makes the whole
    # range untrue: "$500.00" claims a solo act gets $500.
    assert gp.range_text(gig) == gp.PAY_TBD

    # Per artist it stays precise, which is where precision matters.
    fb, _ = gp.quote_for_artist(gig, {"band_formats": "Full Band"})
    solo, _ = gp.quote_for_artist(gig, {"band_formats": "Solo"})
    assert fb == "$500.00"
    assert solo == gp.PAY_TBD


def test_a_complete_ladder_is_untouched():
    """The additive guarantee: every gig that prices what it accepts quotes
    exactly what it always did."""
    gig = {"pay": 300, "artist_type": "Live Band",
           "band_formats": "Solo,Full Band",
           "pay_solo": 30000, "pay_duo": None, "pay_trio": None,
           "pay_full_band": 50000}
    assert gp.range_text(gig) == "$300.00 – $500.00"
    assert gp.quote_for_artist(gig, {"band_formats": "Solo"})[0] == "$300.00"
    assert gp.quote_for_artist(
        gig, {"band_formats": "Full Band"})[0] == "$500.00"


def test_a_free_ladder_quotes_free_not_TBD():
    """A charity night priced by lineup. Every rung is zero and every rung
    is an answer."""
    gig = {"pay": 0, "artist_type": "Live Band",
           "band_formats": "Solo,Full Band",
           "pay_solo": 0, "pay_duo": 0, "pay_trio": 0, "pay_full_band": 0}
    assert gp.range_text(gig) == "$0.00"
    assert gp.quote_for_artist(gig, {"band_formats": "Solo"})[0] == "$0.00"


# ── the row enrichment every calendar and feed passes through ─────────

@pytest.mark.parametrize("flat,full_band,viewer,expected", [
    (None, None, "Solo", "TBD"),
    (None, None, None, "TBD"),
    (0, None, "Solo", "$0.00"),
    (0, None, None, "$0.00"),
    (200, None, "Solo", "$200.00"),
    # Partial ladder, no flat figure: TBD for the lineup nobody priced.
    (None, 50000, "Solo", "TBD"),
    (None, 50000, "Full Band", "$500.00"),
    (None, 50000, None, "TBD"),
])
def test_the_calendar_card_agrees_with_everything_else(flat, full_band,
                                                       viewer, expected):
    """`_enrich_pay_summary` is the one place the artist calendar and the
    public feed both pass their rows through, so it is where a disagreement
    with the modal or the blast would show up first."""
    from backend.routes.gigs import _enrich_pay_summary
    row = {"pay": flat, "artist_type": "Live Band",
           "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_solo": None, "pay_duo": None, "pay_trio": None,
           "pay_full_band": full_band}
    _enrich_pay_summary([row], viewer_formats=viewer)
    assert row["pay_summary"] == expected


# ── storage: a cleared field must not come back as a zero ─────────────

def test_a_cleared_pay_field_posts_null():
    """`getSlotData` used to read the pay input as `value || '0'`, so the
    venue cleared the box to say "not decided" and the save stored a zero.
    The gig reopened reading "$0.00" -- their open question turned into an
    agreement they never made."""
    js = (ROOT / "app/static/js/venue.create-gigs.js").read_text()
    assert "const pay = (amountRaw === '' || isNaN(payParsed)) ? null : payParsed;" in js
    assert "slot-pay-amount')?.value || '0'" not in js.replace(
        "slot-pay-amount')?.value || '0').replace(/,/g, '')) || 0", ""), (
        "a read of the pay input still defaults to '0'")


def test_a_null_pay_survives_the_slot_time_sync():
    """`MAX(pay)` over the slots is NULL only when EVERY slot is unpriced --
    a TBD gig. Coercing it to 0 turned "no price set" into "agreed free" on
    the one path the venue cannot see: a slot-time edit."""
    py = (ROOT / "backend/routes/gigs.py").read_text()
    assert "times[2] if times[2] is not None else 0" not in py, (
        "the slot-time sync still floors a TBD gig at zero")


def test_the_gig_route_passes_an_explicit_null_through(db):
    """End to end, against the real schema: a slot posted with pay=null
    stores NULL, and a slot posted with pay=0 stores 0. `data.get("pay", 0)`
    only defaults when the KEY is absent, which is what makes this work --
    easy to break by "tidying" it to `data.get("pay") or 0`."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(9910, 'T', 'B', 'tbd@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (9910, 9910, 'TBD Room')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status,
                              is_multi_slot, artist_type)
                       VALUES (9910, 9910, '2099-06-06', NULL, 'open', 1,
                               'Live Band')"""))
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number, pay,
                              start_time, end_time)
                       VALUES (9910, 9910, 1, NULL, '19:00', '21:00'),
                              (9911, 9910, 2, 0, '21:00', '23:00')"""))
    db.commit()

    rows = db.execute(text("SELECT id, pay FROM gig_slots "
                           "WHERE gig_id = 9910 ORDER BY id")).mappings().all()
    assert rows[0]["pay"] is None, (
        "a NULL pay did not survive the INSERT -- gig_slots.pay is "
        "DEFAULT 0, so this only works while the column is passed")
    assert rows[1]["pay"] == 0

    g = dict(db.execute(text("SELECT pay FROM gigs WHERE id = 9910"))
             .mappings().first())
    assert g["pay"] is None

    # And the two render differently.
    assert format_pay_summary_with_sign(dict(rows[0])) == gp.PAY_TBD
    assert format_pay_summary_with_sign(dict(rows[1])) == "$0.00"


def test_the_frontend_formatter_answers_all_three_too(tmp_path):
    """Executed, not grepped. `window.formatPaySummary` is the frontend's
    single source of truth for a pay figure, and a mutation that put
    `Number(x) || 0` back survived a source-text assertion -- which is the
    whole reason this runs the function."""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    probe = r"""
      const fs = require('fs');
      const src = fs.readFileSync('app/static/js/api-globals.js', 'utf8');
      const i = src.indexOf('function formatPaySummary');
      if (i < 0) { console.error('formatPaySummary is gone'); process.exit(2); }
      const body = src.slice(i, src.indexOf('\n  }', i) + 4);
      const m = src.match(/var GF_PAY_TBD = '([^']+)'/);
      const f = new Function(
        'var GF_PAY_TBD=' + JSON.stringify(m[1]) + ';' + body
        + '; return formatPaySummary;')();
      console.log(JSON.stringify({
        tbd_word:   m[1],
        a_figure:   f({pay: 200}),
        cents:      f({pay: 200.5}),
        free:       f({pay: 0}),
        nothing:    f({pay: null}),
        missing:    f({}),
        empty_str:  f({pay: ''}),
        junk:       f({pay: 'abc'}),
        precomputed: f({pay_summary: 'TBD'}),
        door:       f({pay: 12.5, deal_type: 'door',
                       guarantee_cents: 1000, door_pct: 50}),
        door_empty: f({pay: null, deal_type: 'door',
                       guarantee_cents: 0, door_pct: 0}),
      }));
    """
    res = subprocess.run(["node", "-e", probe], capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)

    assert got["tbd_word"] == gp.PAY_TBD
    assert got["a_figure"] == "$200.00", got
    assert got["cents"] == "$200.50", got
    # A charity night.
    assert got["free"] == "$0.00", got
    # No price set.
    assert got["nothing"] == gp.PAY_TBD, got
    assert got["missing"] == gp.PAY_TBD, got
    assert got["empty_str"] == gp.PAY_TBD, got
    assert got["junk"] == gp.PAY_TBD, got
    assert got["precomputed"] == gp.PAY_TBD, got
    # A door deal is a known formula, not an unknown price.
    assert got["door"] == "$10.00 guarantee + 50% of door", got
    assert got["door_empty"] == gp.PAY_TBD, got


def test_update_gig_does_not_floor_a_TBD_gig_at_zero(db):
    """Behavioral, because a grep did not hold it.

    `update_gig` re-derives `gigs.pay` from `MAX(pay)` over the slots after
    a slot edit. That MAX is NULL only when every slot is unpriced -- a TBD
    gig -- and any coercion here (`is not None else 0`, `or 0`) turns "no
    price set" into "agreed free" on the one path the venue cannot see: an
    edit that never touched the pay field.

    `booked_edit_gig` carries the same block and the same risk; it is the
    sibling CLAUDE.md warns about for exactly this kind of fix.
    """
    from backend.routes import gigs as gigs_routes

    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(9920, 'T', 'B', 'tbd2@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (9920, 9920, 'TBD Room 2')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status,
                              is_multi_slot, artist_type, band_formats)
                       VALUES (9920, 9920, '2099-07-07', NULL, 'open', 1,
                               'Live Band', 'Solo')"""))
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number, pay,
                              start_time, end_time, artist_type, band_formats)
                       VALUES (9920, 9920, 1, NULL, '19:00', '21:00',
                               'Live Band', 'Solo')"""))
    db.commit()

    user = types.SimpleNamespace(id=9920, is_admin='false')
    gigs_routes.update_gig(9920, {
        "date": "2099-07-07",
        "slots": [{"start_time": "20:00", "end_time": "22:00", "pay": None,
                   "artist_type": "Live Band", "band_formats": "Solo",
                   "styles": "Rock", "repertoire": "Covers"}],
    }, user=user, db=db)

    pay = db.execute(text("SELECT pay FROM gigs WHERE id = 9920")).scalar()
    assert pay is None, (
        f"a slot-time edit turned a TBD gig into a ${pay} gig")
    slot_pay = db.execute(
        text("SELECT pay FROM gig_slots WHERE gig_id = 9920")).scalar()
    assert slot_pay is None, f"the slot was floored at {slot_pay}"


def test_both_slot_time_sync_sites_are_fixed():
    """There are two, in `update_gig` and `booked_edit_gig`, and they are
    the shape this codebase keeps half-fixing. The behavioral test above
    covers one; this one refuses to let the other drift."""
    py = (ROOT / "backend/routes/gigs.py").read_text()
    sites = re.findall(
        r'\{"gid": gig_id, "st": times\[0\], "et": times\[1\], "pay": ([^}]+)\}',
        py)
    assert len(sites) == 2, f"expected 2 slot-time sync sites, found {sites}"
    for expr in sites:
        assert expr.strip() == "times[2]", (
            f"a coercion crept back into the slot-time sync: {expr!r}")
