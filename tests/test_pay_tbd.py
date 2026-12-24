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


def _templates_without_comments():
    """`email_templates.py` with its Python COMMENTS blanked.

    2026-12-24. A comment is prose, and a comment that quotes the shape a
    sweep is looking for reads to that sweep as the shape itself -- the
    standing trap in this repo, hit a fifth time here when
    `tax_1099_issued` arrived with a note saying it *"mentions neither
    {{date}} nor {{pay}}"*, which this file then reported as a bare
    placeholder in a template body.

    It must be `tokenize` and NOT a regex. Every template body is a
    triple-quoted HTML string stuffed with hex colors -- `#f8f9fa`,
    `#111827` -- so a `#.*$` strip mangles the very bodies being
    checked, and would do it silently.

    Comment positions are blanked rather than deleted so byte offsets
    still line up with the real file, which is what the failure message
    quotes.
    """
    import io
    import tokenize as _tok
    raw = (ROOT / "backend/email_templates.py").read_text()
    lines = raw.splitlines(keepends=True)
    starts, off = [], 0
    for ln in lines:
        starts.append(off)
        off += len(ln)
    out = list(raw)
    for t in _tok.generate_tokens(io.StringIO(raw).readline):
        if t.type != _tok.COMMENT:
            continue
        (r1, c1), (r2, c2) = t.start, t.end
        a = starts[r1 - 1] + c1
        b = starts[r2 - 1] + c2
        for k in range(a, min(b, len(out))):
            if out[k] != "\n":
                out[k] = " "
    return "".join(out)


def test_every_template_that_prints_pay_puts_the_sign_outside_it():
    """The strip above matches "${{pay}}" literally, so a template that
    writes the sign any other way ("$ {{pay}}", "{{pay}} USD") escapes it.
    Pinned so a new template cannot reintroduce "$TBD"."""
    tpl = _templates_without_comments()
    # PRESENCE half first: four absence assertions are vacuous if the
    # comment-stripper ever returns an empty string or mangles the file.
    assert tpl.count("{{pay}}") >= 5, (
        f"only {tpl.count('{{pay}}')} occurrences of the placeholder "
        "survived the comment strip; the sweep is reading nothing")
    assert "#f8f9fa" in tpl, (
        "a hex color was eaten by the comment strip, so the bodies this "
        "checks are not the bodies that ship")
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
                    "email, password, is_admin) VALUES "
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
                    "email, password, is_admin) VALUES "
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


def test_an_unpriced_slot_reopens_empty_not_as_zero():
    """2026-11-20, the owner: *"Draft gig on Dec 1, can't change pay to TBD,
    doesn't save values when reopening..."*

    Both halves of that were one defect, and it was on the way IN, not the
    way out. The save had been storing NULL correctly all along; four
    `addSlotRow` call sites each opened with `parseFloat(slot.pay) || 0`,
    and `parseFloat(null)` is NaN, so a slot with no price arrived as a hard
    zero. `_formatPayAmount` never saw the absence, rendered "0.00", and the
    venue read that as their clearing having been thrown away.

    Four sites is the number CLAUDE.md warns about for this feature, so they
    now share one `_payParts`, and this test drives it for every shape a
    stored figure can take."""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    probe = r"""
      const fs = require('fs');
      const src = fs.readFileSync('app/static/js/venue.create-gigs.js', 'utf8');
      const grab = (n) => {
        const i = src.indexOf('function ' + n);
        if (i < 0) { console.error(n + ' is gone'); process.exit(2); }
        return src.slice(i, src.indexOf('\n  }', i) + 4);
      };
      const pre = 'function formatWithCommas(x){return String(x)'
        + '.replace(/\\B(?=(\\d{3})+(?!\\d))/g,",");}';

      // The composition is EXTRACTED, not reimplemented. The first version
      // of this probe hardcoded its own copy of addSlotRow's `_given` test
      // and of the venue default, so two mutations of the real code
      // survived: the test could not see them. Pull the actual statements
      // out of the file instead.
      const pick = (startPat, endPat) => {
        const i = src.indexOf(startPat);
        if (i < 0) { console.error('missing: ' + startPat); process.exit(2); }
        const j = src.indexOf(endPat, i);
        if (j < 0) { console.error('unterminated: ' + startPat); process.exit(2); }
        return src.slice(i, j + endPat.length);
      };
      // addSlotRow's own three lines that choose stored-vs-default.
      const chooser = pick('const _given =', 'defaultPay.cents;');
      // getDefaultSlotPay, which decides whether a venue HAS a default.
      const defaults = grab('getDefaultSlotPay');

      const mk = (venueData) => new Function(
        pre + grab('_payParts') + grab('_formatPayAmount') + defaults
        + 'var venueData=' + JSON.stringify(venueData) + ';'
        + ';return function(stored, isNew){'
        + ' var defaultPay = getDefaultSlotPay();'
        + ' var p = isNew ? {dollars:"",cents:""} : _payParts(stored);'
        + ' var payDollars = p.dollars, payCents = p.cents;'
        + ' ' + chooser
        + ' return _formatPayAmount(useDollars, useCents);};')();
      // NULL is "no standing rate"; a stored 0 is a FREE standing rate.
      // 2026-11-20: this fixture passed 0 for "none", which was right
      // while Default Pay was two boxes that could not express blank. It
      // is one box now and blank stores NULL, so 0 means what it says.
      const noDefault = mk({default_pay_dollars: null, default_pay_cents: null});
      const withDefault = mk({default_pay_dollars: 200, default_pay_cents: 0});
      const freeDefault = mk({default_pay_dollars: 0, default_pay_cents: 0});
      const probeOne = (f) => ({
        new_slot:    f(null, true),
        stored_tbd:  f(null, false),
        stored_zero: f(0, false),
        stored_str0: f('0', false),
        stored_800:  f(800, false),
        stored_cents: f(200.5, false),
        stored_big:  f(10000, false),
        stored_junk: f('abc', false),
      });
      console.log(JSON.stringify({
        no_default: probeOne(noDefault),
        with_default: probeOne(withDefault),
        free_default: probeOne(freeDefault),
      }));
    """
    res = subprocess.run(["node", "-e", probe], capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    nd, wd, fd = got["no_default"], got["with_default"], got["free_default"]

    # A venue with a FREE standing rate is not a venue with none. This is
    # the distinction the single Default Pay box made expressible, and the
    # reason `getDefaultSlotPay` stopped inferring "0 means unset".
    assert fd["new_slot"] == "0.00", fd
    assert nd["new_slot"] == "", nd
    assert fd["stored_tbd"] == "", (
        "a slot stored as unpriced must stay unpriced even at a venue "
        "whose standing rate is free")

    # A brand-new slot takes the venue's standing Default Pay, or nothing
    # when the venue has none. This is the case '' is reserved for.
    assert nd["new_slot"] == "", nd
    assert wd["new_slot"] == "200.00", wd

    # A slot STORED as unpriced stays unpriced -- at BOTH venues. The
    # stored absence has to beat the standing default, or a venue with a
    # Default Pay could never clear one gig: every reopen would put the
    # figure back and the venue would be right to call that "doesn't save".
    assert nd["stored_tbd"] == "", nd
    assert wd["stored_tbd"] == "", wd

    # A stored ZERO is a price (a charity night) and survives as one.
    for d in (nd, wd):
        assert d["stored_zero"] == "0.00", d
        assert d["stored_str0"] == "0.00", d

    # Real figures round-trip unchanged, commas and cents included.
    for d in (nd, wd):
        assert d["stored_800"] == "800.00", d
        assert d["stored_cents"] == "200.50", d
        assert d["stored_big"] == "10,000.00", d
        # Unparseable reads as absent rather than as the junk itself.
        assert d["stored_junk"] == "", d


def _js_code_lines(src):
    """`src` with comment-only lines dropped.

    Because a grep over a 252KB file matches the CODE and the PROSE ABOUT
    the code equally well, and the prose here quotes the exact defect by
    name. This is the fifth test in this repo to have matched its own
    documentation; `tests/test_booking_mode.py:_code_only` is the Python
    equivalent and exists for the same reason.

    LINE-based, deliberately. The first attempt was a character scanner
    that also stripped string literals, and it desynced on the first JS
    regex literal containing a quote (`/'/`) -- it then ate real code and
    reported every pattern absent, which is a test that passes by being
    blind. Line filtering cannot do that: the worst it can do is leave a
    comment in, which fails loudly instead.
    """
    kept, in_block = [], False
    for line in src.splitlines():
        t = line.strip()
        if in_block:
            # A /* ... */ block's continuation lines are indented prose and
            # start with no marker at all, which is how the first version of
            # this filter kept them -- and the block right above `_payParts`
            # quotes the defect verbatim, so the test matched its own
            # explanation.
            if "*/" in t:
                in_block = False
            continue
        if t.startswith("//"):
            continue
        if t.startswith("/*") or t.startswith("*"):
            if t.startswith("/*") and "*/" not in t:
                in_block = True
            continue
        kept.append(line)
    return "\n".join(kept)


def test_every_slot_row_reopen_site_goes_through_one_helper():
    """There were four, which is the number CLAUDE.md names for this
    feature's write sites, and all four had the same coercion. A fifth
    added later with the same shape would reintroduce the bug on one path
    only -- the hardest kind to notice."""
    js = _js_code_lines(
        (ROOT / "app/static/js/venue.create-gigs.js").read_text())
    assert "parseFloat(slot.pay) || 0" not in js, (
        "a slot-pay read still coerces an absent figure to zero")
    assert "parseFloat(gig.pay) || 0" not in js, (
        "a gig-pay read still coerces an absent figure to zero")
    # Every addSlotRow call that passes a stored figure uses the helper.
    assert js.count("_payParts(") >= 5, (
        "expected the four reopen sites plus the definition")


# ── clearing a ladder ─────────────────────────────────────────────────

def test_an_empty_ladder_clears_the_rungs(db):
    """2026-11-20, the owner: *"Draft gig on Dec 1, can't change pay to TBD,
    doesn't save values when reopening..."*

    The ladder was the half of that no amount of work on the pay field could
    have fixed. `save_ladder` early-returned on an empty ladder, so emptying
    every fee box ran no UPDATE at all -- a silent no-op. Gig 775 sat on
    four $800 rungs with `pay IS NULL`, so `has_ladder` was true and
    `range_text` answered "$800.00" for a night the venue had cleared. There
    was no way to un-price a gig from the form.

    The key's PRESENCE is the signal, not its truthiness. Absent means "I am
    not talking about the ladder"; `{}` means "there is no ladder"."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password, is_admin) VALUES "
                    "(9930, 'C', 'L', 'clear@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (9930, 9930, 'Clearable Room')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status,
                              is_multi_slot, artist_type, band_formats,
                              pay_solo, pay_duo, pay_trio, pay_full_band)
                       VALUES (9930, 9930, '2099-08-08', NULL, 'open', 1,
                               'Live Band', 'Solo,Duo,Trio,Full Band',
                               80000, 80000, 80000, 80000)"""))
    db.commit()

    cols = "pay_solo, pay_duo, pay_trio, pay_full_band"
    read = lambda: dict(db.execute(  # noqa: E731
        text(f"SELECT {cols} FROM gigs WHERE id = 9930")).mappings().first())

    # Gig 775's exact shape: rungs with no flat figure behind them.
    before = read()
    assert before["pay_full_band"] == 80000
    assert gp.has_ladder(before) is True
    assert gp.range_text({**before, "artist_type": "Live Band",
                          "band_formats": "Solo,Duo,Trio,Full Band",
                          "pay": None}) == "$800.00"

    # NO key: says nothing. The rungs must survive -- an edit that never
    # mentions the ladder must not wipe one.
    gp.save_ladder(db, 9930, 9930, {"title": "unrelated edit"})
    db.commit()
    assert read() == before, "an edit that said nothing about pay wiped it"

    # EMPTY key: says there is no ladder.
    gp.save_ladder(db, 9930, 9930, {"pay_ladder": {}})
    db.commit()
    after = read()
    assert all(v is None for v in after.values()), after
    # NULL, not 0: zeros would leave the gig pricing every lineup at free.
    assert gp.has_ladder(after) is False
    assert gp.range_text({**after, "artist_type": "Live Band",
                          "band_formats": "Solo,Duo,Trio,Full Band",
                          "pay": None}) is None
    row = {**after, "pay": None}
    assert format_pay_summary_with_sign(row) == gp.PAY_TBD

    # And a real ladder still writes.
    gp.save_ladder(db, 9930, 9930, {"pay_ladder": {"Full Band": "500"}})
    db.commit()
    assert read()["pay_full_band"] == 50000


def test_the_editor_sends_an_empty_ladder_only_when_it_shows_empty_boxes():
    """The backend reads the key's presence, so the form has to be precise
    about when it sends one. A slot showing NO fee boxes -- a DJ, a Door
    Split slot, a slot with no lineup ticked -- has no opinion about the
    ladder and must not wipe one the venue set on a day the slot looked
    different."""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = ROOT / "tests/js/gig_pay_ladder_dom.js"
    res = subprocess.run(["node", str(script)], capture_output=True,
                         text=True, timeout=120)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        pytest.skip("jsdom not installed")
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-2000:]
    # The DOM suite owns the cases; this just refuses to let it be skipped
    # silently, which is how a vacuous pass would look.
    assert "clears the ladder" in res.stdout, (
        "the DOM suite no longer covers clearing a ladder")


# ── the cents a venue typed ───────────────────────────────────────────

@pytest.mark.parametrize("typed,dollars,cents", [
    # The reported shapes: binary float arrives short of the decimal, so
    # `int()` truncated the cents by one. 300.07 is 300.0699999... in
    # binary, and `int(0.0699999 * 100)` is 6.
    ("300.07", 300, 7),
    ("250.29", 250, 29),
    ("100.57", 100, 57),
    # A typed ZERO is a figure and stays one -- a charity standing rate is
    # an answer, which is the whole point of the three states.
    ("0", 0, 0),
    ("200", 200, 0),
    ("200.5", 200, 50),
    ("150.00", 150, 0),
    ("1234.99", 1234, 99),
    # A rounded 100 is a whole dollar, not a hundred cents.
    ("99.995", 100, 0),
    # The form sends what the venue sees, commas and all.
    ("1,200.07", 1200, 7),
    ("$250.29", 250, 29),
    # BLANK is not a figure: NULL in both columns, rendered TBD.
    ("", None, None),
    ("   ", None, None),
    (None, None, None),
    ("abc", None, None),
])
def test_a_venues_default_pay_keeps_the_cents_it_typed(typed, dollars, cents):
    """Both creation paths truncated instead of rounding, so a venue that
    typed $300.07 was stored at $300.06 -- and that figure then prefills
    every gig they post, which is what the artist is advertised and what
    the venue is charged. The PUT path binds the two integers the form
    sends and had always been right, so creation and editing disagreed.

    One splitter now owns it, which is the real fix: three copies of the
    same arithmetic is how the truncation survived in two of them while
    the third was correct."""
    from backend.routes.venues import split_default_pay
    assert split_default_pay(typed) == (dollars, cents)


def test_all_three_default_pay_paths_use_the_one_splitter():
    """Signup, the Add Venue modal's `create_venue`, and the edit page's
    PUT. A fourth copy of the arithmetic is the thing to refuse."""
    import re as _re
    for rel in ("backend/routes/auth.py", "backend/routes/venues.py"):
        src = (ROOT / rel).read_text()
        code = "\n".join(l for l in src.split("\n")
                          if not l.strip().startswith("#"))
        assert "split_default_pay" in code, f"{rel} does not use the splitter"
        # No file may re-derive the cents itself.
        assert not _re.search(r"default_pay_cents\s*=\s*(int|round)\(", code), (
            f"{rel} has its own copy of the cents arithmetic again")


def test_a_blank_default_pay_leaves_both_columns_null(db):
    """Blank means TBD, and TBD is NULL -- not 0, which would read as a
    charity standing rate and prefill every new gig at $0.00."""
    from backend.routes.venues import split_default_pay
    d, c = split_default_pay("")
    assert (d, c) == (None, None)

    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password, is_admin) VALUES "
                    "(9970, 'T', 'B', 'blankpay@example.com', 'x', 'false')"))
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name,
                              default_pay_dollars, default_pay_cents)
                       VALUES (9970, 9970, 'Blank Pay Room', :d, :c)"""),
               {"d": d, "c": c})
    db.commit()
    row = dict(db.execute(text("""SELECT default_pay_dollars, default_pay_cents
                                    FROM venues WHERE id = 9970""")
                          ).mappings().first())
    assert row["default_pay_dollars"] is None, row
    assert row["default_pay_cents"] is None, row
    # And that is what the gig editor prefills from, so a new slot opens TBD.
    assert gp.default_pay_cents(db, 9970) is None


# ── clearing a ladder ─────────────────────────────────────────────────

def test_an_empty_ladder_clears_the_rungs(db):
    """2026-11-20, the owner: *"Draft gig on Dec 1, can't change pay to TBD,
    doesn't save values when reopening..."*

    The ladder was the half of that no amount of work on the pay field could
    have fixed. `save_ladder` early-returned on an empty ladder, so emptying
    every fee box ran no UPDATE at all -- a silent no-op. Gig 775 sat on
    four $800 rungs with `pay IS NULL`, so `has_ladder` was true and
    `range_text` answered "$800.00" for a night the venue had cleared. There
    was no way to un-price a gig from the form.

    The key's PRESENCE is the signal, not its truthiness. Absent means "I am
    not talking about the ladder"; `{}` means "there is no ladder"."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password, is_admin) VALUES "
                    "(9930, 'C', 'L', 'clear@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (9930, 9930, 'Clearable Room')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status,
                              is_multi_slot, artist_type, band_formats,
                              pay_solo, pay_duo, pay_trio, pay_full_band)
                       VALUES (9930, 9930, '2099-08-08', NULL, 'open', 1,
                               'Live Band', 'Solo,Duo,Trio,Full Band',
                               80000, 80000, 80000, 80000)"""))
    db.commit()

    cols = "pay_solo, pay_duo, pay_trio, pay_full_band"
    read = lambda: dict(db.execute(  # noqa: E731
        text(f"SELECT {cols} FROM gigs WHERE id = 9930")).mappings().first())

    # Gig 775's exact shape: rungs with no flat figure behind them.
    before = read()
    assert before["pay_full_band"] == 80000
    assert gp.has_ladder(before) is True
    assert gp.range_text({**before, "artist_type": "Live Band",
                          "band_formats": "Solo,Duo,Trio,Full Band",
                          "pay": None}) == "$800.00"

    # NO key: says nothing. The rungs must survive -- an edit that never
    # mentions the ladder must not wipe one.
    gp.save_ladder(db, 9930, 9930, {"title": "unrelated edit"})
    db.commit()
    assert read() == before, "an edit that said nothing about pay wiped it"

    # EMPTY key: says there is no ladder.
    gp.save_ladder(db, 9930, 9930, {"pay_ladder": {}})
    db.commit()
    after = read()
    assert all(v is None for v in after.values()), after
    # NULL, not 0: zeros would leave the gig pricing every lineup at free.
    assert gp.has_ladder(after) is False
    assert gp.range_text({**after, "artist_type": "Live Band",
                          "band_formats": "Solo,Duo,Trio,Full Band",
                          "pay": None}) is None
    row = {**after, "pay": None}
    assert format_pay_summary_with_sign(row) == gp.PAY_TBD

    # And a real ladder still writes.
    gp.save_ladder(db, 9930, 9930, {"pay_ladder": {"Full Band": "500"}})
    db.commit()
    assert read()["pay_full_band"] == 50000


def test_the_editor_sends_an_empty_ladder_only_when_it_shows_empty_boxes():
    """The backend reads the key's presence, so the form has to be precise
    about when it sends one. A slot showing NO fee boxes -- a DJ, a Door
    Split slot, a slot with no lineup ticked -- has no opinion about the
    ladder and must not wipe one the venue set on a day the slot looked
    different."""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = ROOT / "tests/js/gig_pay_ladder_dom.js"
    res = subprocess.run(["node", str(script)], capture_output=True,
                         text=True, timeout=120)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        pytest.skip("jsdom not installed")
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-2000:]
    # The DOM suite owns the cases; this just refuses to let it be skipped
    # silently, which is how a vacuous pass would look.
    assert "clears the ladder" in res.stdout, (
        "the DOM suite no longer covers clearing a ladder")


# ── the cents a venue typed ───────────────────────────────────────────



# ── the slot an act confirms from its offer email ───────────────────────
#
# 2026-12-01, the owner, on the Confirm-your-slot page an artist reaches
# by clicking through from the offer email: *"the pay is TBD, so it should
# say that instead of $0"*.
#
# `_hold_slot_picker_page` formatted the figure itself, with
# `(s.get("pay") or 0)` -- the collapse `gig_pay.pay_text` exists to end.
# This is the worst surface for it: the act is deciding whether to take
# the booking, and the page told them it paid nothing.


def _picker(pay, effective=None, deal="flat", door=None):
    from backend.routes.gigs import _hold_slot_picker_page
    row = {"venue_name": "The Aztec", "date": "2026-12-01",
           "title": "Test Draft Gig", "artist_name": "The Act",
           "offer_expires_at": None, "offer_sent_at": None,
           "gig_id": 1, "recurring_group_id": None,
           "hold_offer_window_hours": 24}
    slots = [{"id": 9, "slot_number": 2, "start_time": "21:00",
              "end_time": "23:00", "pay": pay, "effective_pay": effective,
              "deal_type": deal, "door_pct": door}]
    return _hold_slot_picker_page("tok", row, slots, picked=True)


def _figure(html):
    import re
    m = re.search(r'font-weight:700;">([^<]*)</span>', html)
    return m.group(1) if m else None


def test_a_night_nobody_priced_says_tbd():
    assert _figure(_picker(None)) == "TBD"


def test_a_charity_night_still_says_zero():
    """The other half, and the one a careless fix breaks: 0 is a figure
    somebody CHOSE. Mapping it to TBD would hide a real decision."""
    assert _figure(_picker(0)) == "$0.00"


def test_a_real_figure_is_unchanged():
    assert _figure(_picker(300)) == "$300.00"
    assert _figure(_picker(312.5)) == "$312.50"


def test_an_override_still_wins_over_the_slot_pay():
    """`effective_pay` is the precomputed per-artist figure and must keep
    precedence -- including when it is 0 while the slot has a figure."""
    assert _figure(_picker(300, effective=450)) == "$450.00"
    assert _figure(_picker(300, effective=0)) == "$0.00"


def test_a_door_deal_with_no_guarantee_reads_tbd_plus_the_door():
    """The door branch appends the percentage to whatever the guarantee
    formatted as, so an unpriced guarantee must not become "$0 + 20%"."""
    assert _figure(_picker(None, deal="door", door=20)) == "TBD + 20% door"
    assert _figure(_picker(0, deal="door", door=20)) == "$0.00 + 20% door"


def test_the_page_does_not_format_the_figure_itself():
    """The durable half. A second copy of the three-state rule is how this
    drifted in the first place -- a dozen call sites each wrote
    `f"${float(x or 0):,.2f}"`."""
    import ast
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/gigs.py").read_text()
    fn = None
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.FunctionDef)
                and node.name == "_hold_slot_picker_page"):
            fn = ast.get_source_segment(src, node) or ""
            break
    assert fn, "_hold_slot_picker_page is gone"
    assert "_gp.pay_text(" in fn, "the page formats the pay itself again"
    body = "\n".join(l for l in fn.splitlines()
                     if not l.strip().startswith("#"))
    assert 'pay") or 0' not in body, "the `or 0` collapse is back"
    assert "import gig_pay as _gp" in fn, (
        "`_gp` is not imported in this function -- every other one in "
        "this file imports it locally, so relying on module scope is a "
        "NameError on the page an artist reaches from their offer email")


# ── one notice per acceptance, and it is the booking ────────────────────
#
# 2026-12-01, the owner, twice: *"after artist confirmed gig, venue user
# received two emails! Only need 1. don't need this one, the hold email
# ... the actual booked email is good"*, then *"activity center has two
# entries for this gig ... let's get rid of hold confirmation path if gig
# is booked successfully"*.
#
# `_run_hold_post_book_pipeline` had a hold-specific step between the
# booking notification and the booking emails: `_notify_venue_accept`,
# which sent a "Hold Accepted" email AND wrote its own Activity Center
# row. So one acceptance produced two of each. The hold-flavoured pair was
# the weaker one -- it formatted the pay inline with `or 0`, printing "$0"
# for an unpriced night where the survivor reads `gig_pay.pay_text` and
# prints "TBD". The whole step is gone.


def _hold_src():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/services/gig_hold.py").read_text()


def _hold_fn(name):
    """A function's source WITHOUT its docstring or comments.

    Both are stripped because the pipeline's docstring now explains the
    removal by naming what was removed -- so an absence assertion over
    the raw text matches the prose and fails. CLAUDE.md says this has
    bitten twice; it bit a third time writing this very file.
    """
    import ast
    src = _hold_src()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            clean = ast.parse(ast.get_source_segment(src, node))
            fn = clean.body[0]
            if (fn.body and isinstance(fn.body[0], ast.Expr)
                    and isinstance(fn.body[0].value, ast.Constant)
                    and isinstance(fn.body[0].value.value, str)):
                fn.body = fn.body[1:]           # drop the docstring
            return ast.unparse(fn)              # comments go with unparse
    raise AssertionError(f"{name} is gone")


def test_the_hold_confirmation_path_is_gone():
    """Not merely silenced: the function itself, so nothing can call it
    back by accident."""
    import ast
    src = _hold_src()
    names = {n.name for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.FunctionDef)}
    assert "_notify_venue_accept" not in names, (
        "the hold-acceptance notifier is back, so a booked gig gives the "
        "venue two emails and two Activity Center rows again")


def test_the_pipeline_does_not_call_it():
    fn = _hold_fn("_run_hold_post_book_pipeline")
    assert "_notify_venue_accept" not in fn
    assert "hold_accept_venue" not in fn


def test_the_booking_notice_and_emails_are_what_survive():
    """What the venue is left with. If either of these goes, removing the
    hold pair leaves an acceptance announced by nothing at all."""
    fn = _hold_fn("_run_hold_post_book_pipeline")
    # Matched as CALLS, not as substrings. Renaming
    # `send_booking_emails` to `send_booking_emails_DISABLED` satisfies a
    # plain `in` -- the original is a prefix of the new name -- and that
    # mutation survived the first draft of this test.
    import ast
    called = set()
    for n in ast.walk(ast.parse(fn)):
        if isinstance(n, ast.Call):
            f = n.func
            called.add(getattr(f, "id", None) or getattr(f, "attr", None))
    assert "notify_gig_booked" in called, (
        f"no in-app notification on a hold acceptance any more: {sorted(c for c in called if c)}")
    assert "send_booking_emails" in called, (
        f"no booking email on a hold acceptance any more: {sorted(c for c in called if c)}")


def test_the_decline_and_expiry_notices_are_untouched():
    """Only the SUCCESS path was duplicated. Nothing else announces a
    decline or a lapse, so those notifiers must stay."""
    import ast
    src = _hold_src()
    names = {n.name for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.FunctionDef)}
    assert "_notify_venue_decline" in names, (
        "a declined offer is now silent on the venue side")


def test_no_hold_sender_formats_a_pay_figure_itself():
    """The collapse that printed "$0" went with the removed step, and it
    must not come back anywhere in this module: `gig_pay.pay_text` is the
    three-state rule's one home."""
    import re
    src = _hold_src()
    body = "\n".join(l for l in src.splitlines()
                      if not l.strip().startswith("#"))
    hits = re.findall(r"""f["']\$\{?[^"']*\bpay\b""", body)
    assert not hits, f"a hold sender formats pay inline again: {hits}"


def test_editing_a_booked_gig_offers_a_save_button_under_node():
    """`tests/js/editing_a_booked_gig_offers_a_save_button.js`.

    2026-12-01: `addBookedSlotRow` used `repertoireRow` without declaring
    it, while its three sibling rows are each declared from `lastRow`.
    Reading an undeclared identifier is a ReferenceError, so the function
    threw on EVERY booked gig and `openBookedGigEdit` aborted two lines
    before the code that shows Save Changes -- after the slot rows were
    built, which is why the venue could change the time and had nothing
    to save it with.

    Behavioural, because nothing static catches it: `node --check` parses
    the file happily, and a grep finds `repertoireRow` declared elsewhere
    in the same file.
    """
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/editing_a_booked_gig_offers_a_save_button.js"],
        capture_output=True, text=True, timeout=120, cwd=str(root))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
