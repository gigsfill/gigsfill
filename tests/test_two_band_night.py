"""An opener at 7 and a headliner at 10, paid differently.

2026-11-16. The owner, after the mixed-act-type fix: *"make sure the
multi-slot is all solid and fixed completely."*

It was not. The ladder was **gig-level only**, collected from the first slot
that showed rungs (`gig-pay-ladder.js:payload`), while the create modal grew
a fee box on *every* Live Band slot. So on the ordinary two-band night the
venue typed $150 on the opener and $400 on the headliner, and the headliner's
figure was prefilled, editable, validated -- and silently discarded. The gig
stored $150, and the headliner was published at $150, quoted $150 in the
digest and the blast, offered $150 by the booking menu, paid $150, and had
$150 written into a signed contract. Nothing anywhere said otherwise, and on
the next edit the box quietly agreed with the gig.

It is the shape venues actually post: five of the six multi-slot gigs on
record carry two distinct slot pays, and the one venue with a rate card
configured gets a ladder on every gig it creates.

The fix is four nullable columns on `gig_slots` plus `gig_pay.ladder_for`,
which prefers the slot's ladder and falls back to the gig's. Two properties
hold it together, and both are tested below:

  * **A slot stores only what DIFFERS from the gig.** Store a copy on every
    band slot instead and `apply_card_to_open_gigs` breaks: a venue saving
    its rate card would be told "applied to 15 open gigs" while every slot
    went on quoting the old figures from behind.
  * **All-or-nothing, never a per-rung COALESCE.** A slot that prices Full
    Band and leaves Trio blank means "a trio gets the flat fee", the same
    thing an unpriced rung already means on a gig.
"""
import json
import os
import shutil
import subprocess
import types

import pytest
from sqlalchemy import text

from backend.services import gig_pay as gp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The gig the modal builds for a two-band night. `pay`, `artist_type`,
# `band_formats` and the gig ladder all come from slot 1 (the opener) --
# venue.create-gigs.js:5603 and gig-pay-ladder.js:payload.
OPENER_LADDER = {"Trio": "120", "Full Band": "150"}
HEADLINE_LADDER = {"Trio": "300", "Full Band": "400"}


def _slice(name, path=("app", "static", "js", "venue.create-gigs.js")):
    """The real text of one function out of the gig-create file.

    Everything in that 252KB file lives inside its DOMContentLoaded
    closure, so nothing in it can be imported. Brace-matching the function
    out and running it with its helpers stubbed drives the SHIPPED code; a
    grep for the field name would pass just as happily with the value
    computed and then thrown away, which is the mistake being guarded here.
    """
    src = open(os.path.join(ROOT, *path)).read()
    start = src.index("function " + name + "(")
    depth, i = 0, src.index("{", start)
    while True:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1


def _user(uid):
    return types.SimpleNamespace(id=uid)


@pytest.fixture
def two_band_night(db, seed_entities):
    """Create the night through the REAL endpoint, as the modal posts it."""
    from backend.routes.gigs import create_gig
    out = create_gig(
        20,
        {
            "date": "2027-02-19",
            "title": "Two bands",
            "pay": 120,
            "artist_type": "Live Band",
            "band_formats": "Trio,Full Band",
            "pay_ladder": OPENER_LADDER,
            "slots": [
                {"slot_number": 1, "start_time": "19:00", "end_time": "21:30",
                 "pay": 120, "artist_type": "Live Band",
                 "band_formats": "Trio,Full Band",
                 "pay_ladder": OPENER_LADDER},
                {"slot_number": 2, "start_time": "22:00", "end_time": "00:30",
                 "pay": 300, "artist_type": "Live Band",
                 "band_formats": "Trio,Full Band",
                 "pay_ladder": HEADLINE_LADDER},
            ],
        },
        user=_user(2), db=db,
    )
    gig_id = out["gig_id"] if isinstance(out, dict) and "gig_id" in out else out["id"]
    slots = db.execute(
        text("SELECT * FROM gig_slots WHERE gig_id = :g ORDER BY slot_number"),
        {"g": gig_id}
    ).mappings().all()
    gig = db.execute(text("SELECT * FROM gigs WHERE id = :g"),
                     {"g": gig_id}).mappings().first()
    return {"gig_id": gig_id, "gig": dict(gig),
            "opener": dict(slots[0]), "headliner": dict(slots[1])}


# ── what gets stored ──────────────────────────────────────────────────────

def test_the_headliners_rungs_survive_the_post(two_band_night):
    """The bug, at its source: before this, slot 2's $400 was never written
    anywhere and the only record of the night was the opener's ladder.

    2026-11-17: the rungs the venue did NOT type are written down too, at
    the lowest one it did ($300) -- which is the figure they resolved to
    anyway, via the flat fallback. Writing them is what makes the answer
    survive a booking, because booking overwrites the column that fallback
    read. See `gig_pay.complete_ladder`.
    """
    headliner = two_band_night["headliner"]
    assert gp.ladder_from_row(headliner) == {
        "Solo": 30000, "Duo": 30000, "Trio": 30000, "Full Band": 40000}
    # The two the venue typed are its own, untouched.
    assert headliner["pay_trio"] == 30000
    assert headliner["pay_full_band"] == 40000


def test_the_opener_stores_nothing_because_it_matches_the_gig(two_band_night):
    """Not an optimisation -- it is what keeps the rate card working. See
    the module docstring and `save_slot_ladder`."""
    opener = two_band_night["opener"]
    assert gp.ladder_from_row(opener) == {}
    assert all(opener[c] is None for c in gp.LADDER_COLUMNS)
    # ...and it is still priced, by the gig -- whose own ladder is complete
    # for the same reason the headliner's is, and resolves every lineup to
    # exactly the figure it resolved to before anything was written down.
    gig = two_band_night["gig"]
    assert gp.ladder_for(gig, opener) == {
        "Solo": 12000, "Duo": 12000, "Trio": 12000, "Full Band": 15000}
    assert gp.base_pay_cents(gig, "Trio", slot_row=opener) == 12000
    assert gp.base_pay_cents(gig, "Solo", slot_row=opener) == 12000, (
        "the flat fallback's answer, now stored rather than recomputed")
    assert gp.range_text(gig, opener) == "$120.00 – $150.00", (
        "and the published range is unmoved")


def test_the_rate_card_still_reaches_a_two_band_night(db, two_band_night):
    """The property the differ-only rule exists for. A venue that saves a
    new card must move the slots that were on the old one -- and must not
    quietly overwrite the headliner's own figure."""
    gp.set_rate_card(db, 20, [("Live Band", "Trio", 20000),
                              ("Live Band", "Full Band", 25000)])
    db.commit()
    moved = gp.apply_card_to_open_gigs(db, 20)
    assert moved == 1, "the card never reached the gig"
    db.commit()

    gig = dict(db.execute(text("SELECT * FROM gigs WHERE id = :g"),
                          {"g": two_band_night["gig_id"]}).mappings().first())
    slots = [dict(r) for r in db.execute(
        text("SELECT * FROM gig_slots WHERE gig_id = :g ORDER BY slot_number"),
        {"g": two_band_night["gig_id"]}).mappings().all()]
    # The opener follows the card...
    assert gp.base_pay_cents(gig, "Full Band", slot_row=slots[0]) == 25000
    # ...and the headliner keeps what the venue typed for it.
    assert gp.base_pay_cents(gig, "Full Band", slot_row=slots[1]) == 40000


# ── what each band is quoted ──────────────────────────────────────────────

def test_each_slot_quotes_its_own_money(two_band_night):
    gig, opener = two_band_night["gig"], two_band_night["opener"]
    head = two_band_night["headliner"]
    assert gp.base_pay_cents(gig, "Full Band", slot_row=opener) == 15000
    assert gp.base_pay_cents(gig, "Full Band", slot_row=head) == 40000
    assert gp.base_pay_cents(gig, "Trio", slot_row=opener) == 12000
    assert gp.base_pay_cents(gig, "Trio", slot_row=head) == 30000
    assert gp.range_text(gig, opener) == "$120.00 – $150.00"
    assert gp.range_text(gig, head) == "$300.00 – $400.00"


def test_the_booking_menu_offers_the_headliners_fee(db, two_band_night):
    """`/api/gigs/{id}/lineup-choices` is what the artist's one-click
    booking reads. Its own slot query was `id, pay, band_formats` -- no
    rungs and no artist_type -- so it answered for the gig, not the slot."""
    from backend.routes import lineup_fees as lf
    db.execute(text("UPDATE artists SET band_formats = 'Trio,Full Band', "
                    "artist_type = 'Live Band' WHERE id = 10"))
    db.commit()

    def choices(slot_id):
        req = types.SimpleNamespace(query_params={
            "slot_id": str(slot_id), "artist_id": "10"})
        out = lf.lineup_choices(two_band_night["gig_id"], req,
                                user=_user(1), db=db)
        return {c["lineup"]: c["pay_cents"] for c in out["choices"]}, out

    opener, o_out = choices(two_band_night["opener"]["id"])
    head, h_out = choices(two_band_night["headliner"]["id"])
    assert opener == {"Trio": 12000, "Full Band": 15000}
    assert head == {"Trio": 30000, "Full Band": 40000}
    assert (o_out["recommended"], o_out["recommended_pay_cents"]) == ("Full Band", 15000)
    assert (h_out["recommended"], h_out["recommended_pay_cents"]) == ("Full Band", 40000)
    assert h_out["ask"] is True


def test_the_headliner_is_paid_what_it_was_offered(db, two_band_night):
    """`resolve_for_booking` is the one both booking endpoints call, and the
    figure it returns is written into slot.pay and then into the contract."""
    db.execute(text("UPDATE artists SET band_formats = 'Full Band', "
                    "artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    gig = two_band_night["gig"]
    assert gp.resolve_for_booking(
        db, gig, 10, slot_row=two_band_night["headliner"],
        requested="Full Band") == ("Full Band", 40000)
    assert gp.resolve_for_booking(
        db, gig, 10, slot_row=two_band_night["opener"],
        requested="Full Band") == ("Full Band", 15000)


def test_the_contract_states_the_headliners_fee(db, two_band_night):
    """The contract's pay line resolved the lineup against the GIG's ladder
    with no slot at all, so a $400 booking could be signed at $150."""
    from backend.routes.contracts import _get_effective_pay_str as _pay
    gig = two_band_night["gig"]
    assert _pay(db, gig, 20, 10, slot_id=two_band_night["headliner"]["id"],
                lineup="Full Band") == "$400.00"
    assert _pay(db, gig, 20, 10, slot_id=two_band_night["opener"]["id"],
                lineup="Full Band") == "$150.00"


def test_the_calendars_show_each_slots_own_range(db, two_band_night):
    """`_enrich_pay_summary` is where the artist's card, the venue calendar
    and the public feed all get their figures."""
    from backend.routes.gigs import _enrich_pay_summary
    gig = two_band_night["gig"]
    rows = _enrich_pay_summary(
        [dict(two_band_night["opener"]), dict(two_band_night["headliner"])],
        gig_row=gig)
    assert [(r["pay_low_cents"], r["pay_high_cents"]) for r in rows] == [
        (12000, 15000), (30000, 40000)]
    # And resolved against one artist, each slot names that artist's rung.
    rows = _enrich_pay_summary(
        [dict(two_band_night["opener"]), dict(two_band_night["headliner"])],
        viewer_formats="Full Band", gig_row=gig)
    assert [r["pay_lineup_cents"] for r in rows] == [15000, 40000]


# ── the all-or-nothing rule ───────────────────────────────────────────────

def test_a_slot_that_prices_one_rung_leaves_the_rest_on_its_flat_fee():
    """NOT a per-rung COALESCE with the gig. Half the slot's ladder and half
    the gig's would be a third set of numbers nobody ever saw."""
    gig = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
           "pay": 120, "pay_trio": 12000, "pay_full_band": 15000}
    slot = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
            "pay": 300, "pay_solo": None, "pay_duo": None,
            "pay_trio": None, "pay_full_band": 40000}
    assert gp.base_pay_cents(gig, "Full Band", slot_row=slot) == 40000
    assert gp.base_pay_cents(gig, "Trio", slot_row=slot) == 30000, (
        "an unpriced rung falls back to the SLOT's flat pay, not the gig's "
        "Trio rung")


def test_a_dj_slot_still_has_no_ladder_at_all():
    """Yesterday's fix, still standing with the slot ladder in front of it:
    a non-Live-Band slot is priced by its flat fee whatever it carries."""
    gig = {"artist_type": "Live Band", "pay": 120, "pay_full_band": 15000}
    dj = {"artist_type": "DJ", "band_formats": "", "pay": 200,
          "pay_solo": None, "pay_duo": None, "pay_trio": None,
          "pay_full_band": 40000}
    assert gp.ladder_for(gig, dj) == {}
    assert gp.has_ladder(gig, dj) is False
    assert gp.base_pay_cents(gig, "Full Band", slot_row=dj) == 20000
    assert gp.accepted_lineups(gig, dj) == []


def test_every_existing_slot_resolves_to_exactly_what_it_did_before():
    """The additive guarantee. Every slot in production has four NULL rungs,
    so each must answer with the gig's ladder, unchanged."""
    gig = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
           "pay": 120, "pay_trio": 12000, "pay_full_band": 15000}
    old = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
           "pay": 300, "pay_solo": None, "pay_duo": None,
           "pay_trio": None, "pay_full_band": None}
    assert gp.ladder_for(gig, old) == {"Trio": 12000, "Full Band": 15000}
    assert gp.base_pay_cents(gig, "Full Band", slot_row=old) == 15000
    assert gp.range_text(gig, old) == "$120.00 – $150.00"


def test_an_edit_that_moves_a_slot_back_onto_the_gig_clears_it(db, two_band_night):
    """`save_slot_ladder` writes NULLs when the two agree. Skipping instead
    would leave the old override behind, and the venue would have no way to
    put the headliner back on the house rate."""
    gp.save_slot_ladder(db, two_band_night["gig_id"], 2,
                        {"pay_ladder": OPENER_LADDER})
    db.commit()
    row = dict(db.execute(
        text("SELECT * FROM gig_slots WHERE gig_id = :g AND slot_number = 2"),
        {"g": two_band_night["gig_id"]}).mappings().first())
    assert gp.ladder_from_row(row) == {}


# ── the browser sends what the backend stores ─────────────────────────────

def test_the_modal_collects_a_ladder_per_slot():
    """`payload()` returning only the first slot's rungs was the bug's
    origin. The gig still takes slot 1's -- it is the fallback and what the
    rate card pushes to -- but each slot now carries its own as well."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    src = os.path.join(ROOT, "app", "static", "js", "gig-pay-ladder.js")
    script = f"""
      const rows = [
        {{Trio: "120", "Full Band": "150"}},
        {{Trio: "300", "Full Band": "400"}},
      ].map(function (ladder) {{
        return {{
          // `querySelector` because `payload()` asks each row whether it is
          // SHOWING fee boxes at all (2026-11-20): boxes that price nothing
          // mean "clear the ladder", while no boxes mean "say nothing". A
          // fake that cannot answer that makes this test fail for the wrong
          // reason -- the same way the missing `removeAttribute` did.
          querySelector: function (sel) {{
            if (sel.indexOf("slot-pay-rung") === -1) return null;
            return Object.keys(ladder).length ? {{}} : null;
          }},
          querySelectorAll: function (sel) {{
            if (sel.indexOf("slot-pay-rung") === -1) return [];
            return Object.keys(ladder).map(function (k) {{
              return {{ value: ladder[k], getAttribute: function () {{ return k; }},
                        removeAttribute: function () {{}} }};
            }});
          }}
        }};
      }});
      global.window = {{}};
      global.document = {{
        getElementById: function () {{ return null; }},
        querySelectorAll: function () {{ return rows; }}
      }};
      eval(require('fs').readFileSync({json.dumps(src)}, 'utf8'));
      const w = global.window.gfGigPay;
      console.log(JSON.stringify({{
        gig: w.payload(),
        perSlot: rows.map(w.rowLadder),
        noRungs: w.rowLadder({{querySelector: function () {{ return null; }},
                               querySelectorAll: function () {{ return []; }}}})
      }}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    # The gig's ladder is the OPENER's -- slot 1, the fallback.
    assert got["gig"] == {"pay_ladder": OPENER_LADDER}
    # Each slot carries its own, which is what used to be thrown away.
    assert got["perSlot"] == [OPENER_LADDER, HEADLINE_LADDER]
    # A slot showing no rungs says nothing, so the backend leaves it NULL.
    assert got["noRungs"] is None


def test_the_save_path_sends_each_slots_own_ladder():
    """`getSlotData` is the ONE place every save path collects its slots:
    create, booked-edit, recurring series, save-as-template. The ladder
    editor producing per-slot rungs is worth nothing if the collector drops
    them on the floor -- which is exactly the shape of the original bug, one
    step further down.

    `getSlotData` lives inside the DOMContentLoaded closure of a 252KB file
    and cannot be imported, so its real text is sliced out by brace matching
    and run with the three helpers it reaches for injected. That runs the
    shipped code; a `grep` for `pay_ladder` would pass just as happily with
    the value computed and then discarded.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    fn = _slice("getSlotData")
    assert "pay_ladder" in fn, "sliced the wrong function"

    script = f"""
      // Two Live Band rows, each with its own rungs, as the ladder editor
      // builds them. Only the selectors getSlotData actually reads.
      function row(rungs, pay) {{
        const q = {{
          ".slot-start": {{}}, ".slot-end": {{}},
          ".slot-pay-amount": {{value: String(pay)}},
          ".slot-artist-type": {{value: "Live Band"}},
          ".slot-door-checkbox": {{checked: false}},
          ".slot-door-guarantee": {{value: "0"}},
          ".slot-door-pct": {{value: "0"}},
        }};
        return {{
          _rungs: rungs,
          querySelector: function (s) {{ return q[s] || null; }},
          querySelectorAll: function (s) {{
            if (s === ".slot-style-cb:checked") return [{{value: "Rock"}}];
            if (s === ".slot-lineup-cb:checked")
              return Object.keys(rungs).map(function (k) {{ return {{value: k}}; }});
            return [];
          }}
        }};
      }}
      const rows = [row({json.dumps(OPENER_LADDER)}, 120),
                    row({json.dumps(HEADLINE_LADDER)}, 300)];
      global.document = {{ querySelectorAll: function () {{ return rows; }} }};
      // The three helpers getSlotData reaches out to.
      function _slotNormalizeInput() {{}}
      function _slot24Get(el) {{ return el ? "19:00" : ""; }}
      global.window = {{ gfGigPay: {{
        // The real module is unit-tested above; here it only has to answer
        // per ROW, so a wrong row reaching it shows up as a wrong ladder.
        rowLadder: function (r) {{ return r && r._rungs ? r._rungs : null; }}
      }} }};
      {fn}
      console.log(JSON.stringify(getSlotData().map(function (s) {{
        return {{pay: s.pay, pay_ladder: s.pay_ladder || null,
                 band_formats: s.band_formats}};
      }})));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert [s["pay_ladder"] for s in got] == [OPENER_LADDER, HEADLINE_LADDER], (
        "each slot must carry its OWN rungs to the backend")
    # The flat pay and the lineups still travel as they always did.
    assert [s["pay"] for s in got] == [120, 300]
    assert got[0]["band_formats"] == "Trio,Full Band"


def test_a_saved_template_remembers_each_bands_fee(db, seed_entities):
    """Templates are how a venue repeats a night. `slots_json` stores the
    shape the form posts, so the rungs travel for free -- and without them a
    saved two-band template came back with both bands on the rate card's
    figure, losing the headliner's fee exactly as the gig used to."""
    from backend.routes import gig_templates as gt
    saved = gt.create_template(
        20,
        {"name": "Two bands", "slots": [
            {"start_time": "19:00", "end_time": "21:30", "pay": 120,
             "artist_type": "Live Band", "band_formats": "Trio,Full Band",
             "pay_ladder": OPENER_LADDER},
            {"start_time": "22:00", "end_time": "00:30", "pay": 300,
             "artist_type": "Live Band", "band_formats": "Trio,Full Band",
             "pay_ladder": HEADLINE_LADDER},
        ]},
        user=_user(2), db=db)
    tpl_id = saved["id"] if isinstance(saved, dict) and "id" in saved else saved["template"]["id"]
    back = gt.list_templates(20, user=_user(2), db=db)
    rows = back["templates"] if isinstance(back, dict) else back
    mine = [t for t in rows if t["id"] == tpl_id][0]
    assert [s.get("pay_ladder") for s in mine["slots"]] == [
        OPENER_LADDER, HEADLINE_LADDER]


def test_applying_a_template_puts_each_ladder_back_in_its_own_row():
    """`addSlotRow` cannot carry rungs -- the fee boxes do not exist until
    the ladder editor builds them -- so `fillRows` writes them in after. It
    must read each slot's own, and leave a slot that stored none on the rate
    card's prefill rather than blanking it."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    src = os.path.join(ROOT, "app", "static", "js", "gig-pay-ladder.js")
    script = f"""
      // Three rows: two from the template, one the template says nothing
      // about (its boxes already hold the rate card's prefill).
      function row() {{
        // `removeAttribute` because `_fillRows` clears `data-derived` on
        // any box it writes a stored figure into (2026-11-20): a figure
        // that came off the template is a price somebody set, not a mirror
        // of the slot's flat pay. A fake that cannot answer that call makes
        // this test fail for the wrong reason.
        var inputs = ["Trio", "Full Band"].map(function (k) {{
          return {{ value: "999",
                    getAttribute: function () {{ return k; }},
                    removeAttribute: function () {{}} }};
        }});
        return {{ _inputs: inputs,
                  querySelector: function () {{ return null; }},
                  querySelectorAll: function (s) {{
                    return s.indexOf("data-rung") !== -1 ? inputs : [];
                  }} }};
      }}
      var rows = [row(), row(), row()];
      global.window = {{}};
      global.document = {{
        getElementById: function () {{ return null; }},
        querySelectorAll: function () {{ return rows; }}
      }};
      eval(require('fs').readFileSync({json.dumps(src)}, 'utf8'));
      global.window.gfGigPay.fillRows([
        {{pay_ladder: {json.dumps(OPENER_LADDER)}}},
        {{pay_ladder: {json.dumps(HEADLINE_LADDER)}}}
      ]);
      setTimeout(function () {{
        console.log(JSON.stringify(rows.map(function (r) {{
          var out = {{}};
          r._inputs.forEach(function (i) {{ out[i.getAttribute()] = i.value; }});
          return out;
        }})));
      }}, 5);
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert got[0] == OPENER_LADDER
    assert got[1] == HEADLINE_LADDER
    assert got[2] == {"Trio": "999", "Full Band": "999"}, (
        "a slot the template priced nothing for must keep its prefill")


def test_what_a_template_remembers_of_a_slot():
    """`_templateSlot` is the strip-down every save-as-template runs through.
    Drives the shipped function, because the field that matters here is the
    one that costs nothing to forget."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    collected = {
        "slot_number": 2, "start_time": "22:00", "end_time": "00:30",
        "pay": 300, "artist_type": "Live Band",
        "band_formats": "Trio,Full Band", "styles": "Rock",
        "deal_type": "flat", "door_pct": 0, "guarantee_cents": 0,
        "apply_override": 0, "requires_equipment": None,
        "pay_ladder": HEADLINE_LADDER,
    }
    script = f"""
      {_slice("_templateSlot")}
      console.log(JSON.stringify({{
        with_rungs: _templateSlot({json.dumps(collected)}),
        without: _templateSlot({json.dumps({k: v for k, v in collected.items()
                                            if k != "pay_ladder"})})
      }}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert got["with_rungs"]["pay_ladder"] == HEADLINE_LADDER
    # The door terms still survive, and the per-gig fields still go.
    assert got["with_rungs"]["deal_type"] == "flat"
    assert "slot_number" not in got["with_rungs"]
    # A flat slot says nothing rather than storing an empty ladder, so the
    # rate card's prefill is what fills its boxes on apply.
    assert "pay_ladder" not in got["without"]


def test_applying_a_template_hands_the_rungs_to_the_ladder_editor():
    """The other half: `applyTemplate` builds the rows, then has to put the
    stored rungs back. Driving the shipped function catches the call being
    dropped -- which a test of `fillRows` alone cannot see."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    tpl = {"slots": [
        {"start_time": "19:00", "end_time": "21:30", "pay": 120,
         "artist_type": "Live Band", "band_formats": "Trio,Full Band",
         "pay_ladder": OPENER_LADDER},
        {"start_time": "22:00", "end_time": "00:30", "pay": 300,
         "artist_type": "Live Band", "band_formats": "Trio,Full Band",
         "pay_ladder": HEADLINE_LADDER},
    ]}
    script = f"""
      var added = [], filled = null, reset = 0, errors = [];
      function showSlotError(m) {{ errors.push(m); }}
      function clearSlotError() {{}}
      function resetSlotBuilder() {{ reset++; }}
      function addSlotRow() {{ added.push(Array.prototype.slice.call(arguments)); }}
      global.window = {{ gfGigPay: {{
        fillRows: function (slots) {{ filled = slots; }}
      }} }};
      {_slice("applyTemplate")}
      applyTemplate({json.dumps(tpl)});
      console.log(JSON.stringify({{
        rows: added.length, reset: reset, errors: errors,
        filled: filled && filled.map(function (s) {{ return s.pay_ladder; }})
      }}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert got["errors"] == [] and got["rows"] == 2 and got["reset"] == 1
    assert got["filled"] == [OPENER_LADDER, HEADLINE_LADDER], (
        "the stored rungs must reach the ladder editor, in slot order")


# ── a door slot is not a rung ─────────────────────────────────────────────

DOOR_SLOT = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
             "pay": 50, "deal_type": "door", "door_pct": 30,
             "guarantee_cents": 5000, "pay_solo": None, "pay_duo": None,
             "pay_trio": None, "pay_full_band": None}
LADDERED_GIG = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
                "pay": 120, "pay_trio": 12000, "pay_full_band": 15000}


def test_a_door_slot_is_priced_by_its_deal_not_by_a_rung():
    """A guarantee plus a share of the door is not a lineup ladder, and the
    two cannot be layered -- the real figure is settled after the show from
    receipts the venue files.

    This is reachable without anyone asking for it: `save_ladder` snapshots
    the venue's rate card whenever the payload is silent, so at a venue with
    a card configured EVERY Live Band gig carries a ladder, door nights
    included. "$50 guarantee + 30% of door" then advertised a flat
    "$120.00 – $150.00"."""
    assert gp.has_ladder(LADDERED_GIG, DOOR_SLOT) is False
    assert gp.ladder_for(LADDERED_GIG, DOOR_SLOT) == {}
    assert gp.range_text(LADDERED_GIG, DOOR_SLOT) is None
    # The guarantee, which is what `pay` mirrors on a door slot.
    assert gp.base_pay_cents(LADDERED_GIG, "Full Band", slot_row=DOOR_SLOT) == 5000
    # It still says which lineups it wants -- that is not a price.
    assert gp.accepted_lineups(LADDERED_GIG, DOOR_SLOT) == ["Trio", "Full Band"]


def test_a_door_booking_is_never_asked_for_a_lineup(db, seed_entities):
    """`resolve_for_booking` WRITES its answer into slot.pay, so a rung
    resolved here would overwrite the guarantee and be charged, paid out and
    settled against."""
    db.execute(text("UPDATE artists SET band_formats = 'Full Band', "
                    "artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    assert gp.resolve_for_booking(db, LADDERED_GIG, 10,
                                  slot_row=DOOR_SLOT) == (None, None)


def test_a_whole_gig_on_a_door_deal_is_the_same():
    """Single-slot door gigs store the terms on `gigs`, so the guard reads
    both rows, not only the slot."""
    gig = dict(LADDERED_GIG, deal_type="door", door_pct=30,
               guarantee_cents=5000, pay=50)
    assert gp.has_ladder(gig) is False
    assert gp.base_pay_cents(gig, "Full Band") == 5000


def test_a_flat_slot_on_the_same_night_still_gets_its_rungs():
    """The guard is per row, not per gig: a door opener must not flatten the
    flat-fee headliner beside it."""
    flat = {"artist_type": "Live Band", "band_formats": "Trio,Full Band",
            "pay": 300, "deal_type": "flat", "pay_solo": None,
            "pay_duo": None, "pay_trio": 30000, "pay_full_band": 40000}
    assert gp.has_ladder(LADDERED_GIG, flat) is True
    assert gp.base_pay_cents(LADDERED_GIG, "Full Band", slot_row=flat) == 40000


# ── the booking-decision modal ────────────────────────────────────────────

def test_the_modal_gives_each_slot_its_own_rungs(db, two_band_night):
    """`gig-modal.js` renders the rungs an artist sees before they book. It
    read ONE gig-level `pay_ladder` and narrowed it per slot by
    `band_formats`, which is right for a night whose slots share a ladder
    and wrong for this one -- both bands read $150."""
    from backend.routes.gig_modal import get_gig_modal_data
    db.execute(text("UPDATE artists SET band_formats = 'Trio,Full Band', "
                    "artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    req = types.SimpleNamespace(
        query_params={"viewer_type": "artist", "viewer_id": "10"})
    data = get_gig_modal_data(two_band_night["gig_id"], req,
                              user=_user(1), db=db)
    by_num = {s["slot_number"]: s for s in data["slots"]}
    assert [(r["lineup"], r["pay_cents"]) for r in by_num[1]["pay_ladder"]] == [
        ("Trio", 12000), ("Full Band", 15000)]
    assert [(r["lineup"], r["pay_cents"]) for r in by_num[2]["pay_ladder"]] == [
        ("Trio", 30000), ("Full Band", 40000)]
    # Each slot also carries its own accepted lineups, so the narrowing in
    # `_ladderRungsFor` is per slot rather than per gig.
    assert by_num[2]["band_formats"] == "Trio,Full Band"


def test_the_modal_renderer_prefers_the_slots_ladder():
    """The browser half. `_ladderPayStr` is what prints the range on an
    unbooked slot."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    src = os.path.join(ROOT, "app", "static", "js", "gig-modal.js")
    gig_level = [{"lineup": "Trio", "pay_cents": 12000},
                 {"lineup": "Full Band", "pay_cents": 15000}]
    slot_level = [{"lineup": "Trio", "pay_cents": 30000},
                  {"lineup": "Full Band", "pay_cents": 40000}]
    script = f"""
      global.window = {{}};
      eval(require('fs').readFileSync({json.dumps(src)}, 'utf8'));
      const data = {{pay_ladder: {json.dumps(gig_level)},
                     band_formats: "Trio,Full Band"}};
      console.log(JSON.stringify({{
        opener: _ladderPayStr({{band_formats: "Trio,Full Band"}}, data, true),
        headliner: _ladderPayStr(
          {{band_formats: "Trio,Full Band", pay_ladder: {json.dumps(slot_level)}}},
          data, true),
        // A DJ slot carries no ladder of its own and accepts no lineups, so
        // the gig's list narrows to nothing rather than to the band's range.
        // A DJ slot: the server sends it an EMPTY list, which must beat
        // the gig's rather than fall through to it.
        dj: _ladderPayStr({{band_formats: "", pay_ladder: []}}, data, true)
      }}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert got["opener"] == "$120.00 – $150.00"
    assert got["headliner"] == "$300.00 – $400.00"
    assert got["dj"] == ""


def test_the_modal_tells_a_dj_slot_it_has_no_rungs_at_all(db, seed_entities):
    """A band at 7 and a DJ at 10. The DJ's slot must carry an EMPTY list,
    not an absent one: `_ladderRungsFor` reads a present array as the
    answer, and anything else sends it back to the gig's ladder -- which is
    how the band's range came to sit on the DJ's slot in the first place."""
    from backend.routes.gigs import create_gig
    from backend.routes.gig_modal import get_gig_modal_data
    out = create_gig(
        20,
        {"date": "2027-03-05", "title": "Band then DJ", "pay": 120,
         "artist_type": "Live Band", "band_formats": "Trio,Full Band",
         "pay_ladder": OPENER_LADDER,
         "slots": [
             {"slot_number": 1, "start_time": "19:00", "end_time": "21:30",
              "pay": 120, "artist_type": "Live Band",
              "band_formats": "Trio,Full Band", "pay_ladder": OPENER_LADDER},
             # What the modal sends for a non-Live-Band slot: no lineups.
             {"slot_number": 2, "start_time": "22:00", "end_time": "00:30",
              "pay": 200, "artist_type": "DJ", "band_formats": ""},
             # ...and a door slot, which has terms rather than a ladder.
             {"slot_number": 3, "start_time": "00:30", "end_time": "02:00",
              "pay": 50, "artist_type": "Live Band",
              "band_formats": "Trio,Full Band", "deal_type": "door",
              "door_pct": 30, "guarantee_cents": 5000},
         ]},
        user=_user(2), db=db)
    gig_id = out["gig_id"] if "gig_id" in out else out["id"]

    req = types.SimpleNamespace(query_params={"viewer_type": "venue",
                                              "viewer_id": "20"})
    data = get_gig_modal_data(gig_id, req, user=_user(2), db=db)
    by_num = {s["slot_number"]: s for s in data["slots"]}
    assert [r["lineup"] for r in by_num[1]["pay_ladder"]] == ["Trio", "Full Band"]
    assert by_num[2]["pay_ladder"] == [], "a DJ slot has no rungs"
    assert by_num[3]["pay_ladder"] == [], "a door slot has terms, not rungs"
    # The gig around them still has its ladder -- the slots simply say no.
    assert [r["lineup"] for r in data["pay_ladder"]] == ["Trio", "Full Band"]
