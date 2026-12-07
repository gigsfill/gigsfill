"""The ladder lives on the GIG, so a feed that cannot see it quotes the flat pay.

2026-12-07, from `gig_pay`'s own runtime warning in the journal:

    [GIG PAY] gig row selected without pay_solo, pay_duo, pay_trio,
    pay_full_band at /opt/gigsfill/backend/routes/gigs.py:81 -- a lineup
    ladder on this gig is invisible, so it will be quoted at the flat pay.

That is the 2026-11-15 bug again ("the artist's calendar card, which reads
slot pay, then showed the flat $200 while the modal one click later showed
their $400"), on three endpoints that pass through the same shared
enricher. `my_gigs` -- the artist's OWN gig list -- selected `g.pay` and not
the four rungs, so `_enrich_pay_summary` built no `_ladder_src` and a slot
with no rung of its own could not inherit one. `get_gig_detail` had the
same gap, and `get_gig_slots` selects no gig row at all.

It matters because the rungs are almost never on the slot: 16 live gigs
carry a ladder and exactly ONE slot carries its own, so 15 of them depend
entirely on the inheritance these three could not do.

WHY A WARNING WAS NOT ENOUGH, and why this file is a sweep. `gig_pay`
warns at RUNTIME, once per site per process, and only when a real request
reaches it -- so it says nothing until somebody loads the page, and then
only into a log nobody reads. Worse, it mis-attributed: until earlier the
same day it walked back to the first frame outside `gig_pay.py`, which is
the shared enricher itself, so every warning blamed one line that holds no
query at all. A missing column in a SELECT is a property of the SOURCE,
and that is where it has to be caught.

The behavioral half below is what keeps the static half honest: it shows
that `gig_row=` actually changes the answer, so the sweep is asserting a
wiring whose effect is demonstrated rather than assumed.
"""
import ast
import re

import pytest

from backend.routes.gigs import _enrich_pay_summary

MODULES = (
    "backend/routes/gigs.py",
    "backend/routes/artists.py",
    "backend/routes/preferred_artists.py",
)

# The gig's rungs, however a query spells them.
LADDER_IN_QUERY = re.compile(r'\bg\.pay_solo\b|\bLADDER_SELECT\b')

# Two call sites are exempt, and the exemption is a DECISION recorded here
# rather than a gap. Both filter to `deal_type == 'door'` before enriching,
# and their own comments say why: "Door deals don't honor overrides (the
# guarantee is the contract), so the door summary is always correct." A
# ladder rung is not what a door slot is paid, so the gig's ladder is
# irrelevant to the only rows they pass.
EXEMPT = {
    ("backend/routes/preferred_artists.py", "get_preferred_artists_with_gigs"):
        "door-only rows: the guarantee is the contract, not a rung",
    ("backend/routes/artists.py", "get_artist_venue_gigs"):
        "door-only rows: the guarantee is the contract, not a rung",
}


def _call_sites():
    """Every _enrich_pay_summary call, with its enclosing function."""
    out = []
    for rel in MODULES:
        src = open("/opt/gigsfill/" + rel, encoding="utf-8").read()
        tree = ast.parse(src)
        fns = [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name != "_enrich_pay_summary":
                continue
            owner = None
            for f in fns:
                if f.lineno <= node.lineno <= f.end_lineno:
                    if owner is None or f.lineno > owner.lineno:
                        owner = f
            if owner is None or owner.name == "_enrich_pay_summary":
                continue
            out.append({
                "module": rel,
                "func": owner.name,
                "lineno": node.lineno,
                "kwargs": {k.arg for k in node.keywords},
                "first_arg": node.args[0] if node.args else None,
                "owner_src": ast.get_source_segment(src, owner) or "",
            })
    return out


# ── the search itself, before anything it claims ────────────────────────
#
# Four absence assertions are vacuous if the sweep finds nothing. A rename
# of the helper, or an AST shape this misses, must redden here and not pass
# quietly as "no violations found".

def test_the_sweep_finds_the_call_sites():
    sites = _call_sites()
    assert len(sites) >= 12, (
        f"only {len(sites)} _enrich_pay_summary call sites found -- the sweep "
        f"is broken, so every assertion below is vacuous")
    funcs = {s["func"] for s in sites}
    for expected in ("my_gigs", "get_gig_detail", "get_gig_slots",
                     "list_gigs", "list_venue_gigs"):
        assert expected in funcs, f"the sweep lost {expected}()"


@pytest.mark.parametrize("site", _call_sites(),
                         ids=lambda s: f"{s['func']}:{s['lineno']}")
def test_every_enricher_call_can_reach_the_gigs_ladder(site):
    """Either the enclosing query selects the rungs, or a gig_row is passed."""
    key = (site["module"], site["func"])
    if key in EXEMPT:
        pytest.skip(f"exempt -- {EXEMPT[key]}")
    reaches = bool(LADDER_IN_QUERY.search(site["owner_src"]))
    assert reaches, (
        f"{site['module']}:{site['lineno']} in {site['func']}() enriches pay "
        f"without the gig's rungs anywhere in the function -- a laddered "
        f"night will be quoted at the flat pay. Add g.pay_solo, g.pay_duo, "
        f"g.pay_trio, g.pay_full_band to the gig SELECT, or fetch them with "
        f"gig_pay.LADDER_SELECT and pass gig_row=.")


@pytest.mark.parametrize("site", _call_sites(),
                         ids=lambda s: f"{s['func']}:{s['lineno']}")
def test_a_slot_list_is_enriched_against_its_gig(site):
    """A list of SLOTS must carry gig_row, or inheritance cannot happen.

    The rungs being present in the function is not enough: `_ladder_src` is
    built from the `gig_row` ARGUMENT, so a slot list enriched without it
    is priced off the slot alone however good the SELECT is. That is the
    half `my_gigs` was missing even after its columns were added.
    """
    key = (site["module"], site["func"])
    if key in EXEMPT:
        pytest.skip(f"exempt -- {EXEMPT[key]}")
    arg = site["first_arg"]
    if arg is None:
        pytest.skip("no positional argument")
    # A list of GIG rows needs no gig_row -- each row IS the gig, and
    # `list_public_gigs` passes exactly that (`[dict(r) for r in rows]`),
    # so shape alone cannot classify these. The discriminator is whether
    # the argument names slots: `[dict(s) for s in slots]`,
    # `slots_by_gig.get(...)`, `[dict(s._mapping) for s in slots]`.
    arg_src = ast.dump(arg)
    if "slot" not in arg_src.lower():
        pytest.skip("gig rows, not a slot list")
    assert "gig_row" in site["kwargs"], (
        f"{site['module']}:{site['lineno']} in {site['func']}() enriches a "
        f"list of slots without gig_row= -- a slot with no rung of its own "
        f"cannot inherit the gig's ladder, so it is quoted at the flat pay.")


# ── and the behavioral half, which is what makes the above mean anything ──

def _laddered_gig():
    """`gigs.pay` is DOLLARS and the four rungs are CENTS.

    Not a detail to guess at: production's laddered gigs read
    `pay=200, pay_solo=20000 ... pay_full_band=40000`, and a fixture in
    dollars makes the range assertions below pass or fail for reasons
    that have nothing to do with the wiring they are testing.
    """
    return {"id": 1, "pay": 200.0, "status": "open",
            "band_formats": "Solo,Duo,Trio,Full Band",
            "pay_solo": 20000, "pay_duo": 30000, "pay_trio": 35000,
            "pay_full_band": 40000}


def _rungless_slot():
    """A slot that states no rung of its own -- the ordinary case.

    16 live gigs carry a ladder; exactly one SLOT does. So this shape is
    what the inheritance exists for.
    """
    return {"slot_id": 11, "slot_number": 1, "pay": 200.0, "status": "open",
            "artist_id": None, "band_formats": None,
            "pay_solo": None, "pay_duo": None, "pay_trio": None,
            "pay_full_band": None}


def test_a_rungless_slot_inherits_the_gigs_ladder():
    slots = _enrich_pay_summary([_rungless_slot()], gig_row=_laddered_gig())
    assert slots[0]["pay_low_cents"] == 20000
    assert slots[0]["pay_high_cents"] == 40000
    # The RUNGS are what is inherited, and only the rungs: `_ladder_src`
    # copies LADDER_COLUMNS and nothing else, so `pay_lineups` stays empty
    # for a slot whose own `band_formats` is NULL. That is shared behavior,
    # identical on `list_gigs` and `list_venue_gigs`, and not something
    # these three endpoints change -- `gig_pay.gig_display_lineups` is what
    # names lineups at the gig level.
    assert "pay_lineups" in slots[0]


def test_without_the_gig_row_the_same_slot_is_quoted_flat():
    """The bug, stated as the control: this is what the three endpoints did.

    If this ever starts returning a range, the two static tests above stop
    meaning anything -- inheritance would be happening without the wiring
    they pin.
    """
    slots = _enrich_pay_summary([_rungless_slot()])
    assert not slots[0].get("pay_low_cents"), (
        "a slot with no rungs and no gig_row must not acquire a range -- "
        "the gig_row argument is the only route to the gig's ladder")
    assert "200" in str(slots[0].get("pay_summary") or "")


def test_a_slot_with_its_own_rungs_keeps_them():
    """All-or-nothing, the same rule as gig_pay.ladder_for.

    The gig's ladder must not overwrite a slot that prices itself, or a
    venue's per-slot pricing silently reverts to the gig's.
    """
    own = _rungless_slot() | {"pay_solo": 50000, "pay_full_band": 90000}
    slots = _enrich_pay_summary([own], gig_row=_laddered_gig())
    assert slots[0]["pay_solo"] == 50000
    assert slots[0]["pay_high_cents"] == 90000


def test_a_booked_slot_still_reads_as_its_settled_figure():
    """What makes adding the columns safe on `my_gigs`, which is mostly booked.

    NOT that a booked row is left alone -- it is not. `_enrich_pay_summary`
    sets `pay_low_cents` / `pay_high_cents` / `pay_lineups` BEFORE it asks
    `row_says_booked`, so a booked slot does acquire the range keys; only
    `pay_summary` is then overwritten with the settled figure. Which is the
    guarantee that counts, because `window.formatPaySummary` returns a
    backend `pay_summary` verbatim -- that is the whole point of the
    2026-11-18 note. The three endpoints fixed here now behave exactly as
    `list_gigs` and `list_venue_gigs` already did.
    """
    booked = _rungless_slot() | {"status": "booked", "artist_id": 7,
                                 "booked_lineup": "Duo", "pay": 275.0}
    slots = _enrich_pay_summary([booked], gig_row=_laddered_gig())
    summary = str(slots[0].get("pay_summary") or "")
    assert "275" in summary, (
        f"a booked slot must read as the figure it settled on, got {summary!r}")
    assert "-" not in summary and "–" not in summary, (
        f"a booked slot must not be quoted a RANGE, got {summary!r}")
