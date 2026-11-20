"""Every surface that shows a gig's pay says which of the three states it is.

2026-11-20, the owner, after the first pass left most surfaces behind:

    *"fix these. if pay is 0, it shoukd say that. if TBD it shoukd say that"*

So: **TBD** when nothing states a figure, **$0.00** for a night both sides
agreed is free, **$N.NN** otherwise. The two that look alike are the ones
that must stay apart -- one is an open question, the other an agreement.

Two idioms destroyed the distinction, and they were everywhere:

    float(a or b or 0)        # Python
    Number(a) || 0            # JS
    if pay > 0: ...           # and the gates built on them

Both faults in one chain: the `or 0` turned "nobody said" into "free", and
an earlier ZERO fell through to a later figure -- so a charity slot on a
$200 gig quoted $200. `gig_pay.first_stated` replaces the chain and
`gig_pay.pay_text` / `window.gfPayText` replace the formatting.

`base_pay_cents` is deliberately NOT part of this: it ends in
`float(flat or 0)` and must, because every charge goes through it. The
display side has its own resolvers. See `tests/test_pay_tbd.py` for the
rule itself; this file is the sweep across the surfaces.
"""
import io
import json
import pathlib
import re
import shutil
import subprocess

import pytest
from sqlalchemy import text

from backend.services import gig_pay as gp

ROOT = pathlib.Path(__file__).resolve().parent.parent


# ── the two shared formatters ─────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [
    (None, "TBD"), ("", "TBD"), ("   ", "TBD"), ("abc", "TBD"),
    (0, "$0.00"), (0.0, "$0.00"), ("0", "$0.00"),
    (200, "$200.00"), (200.5, "$200.50"), ("300.07", "$300.07"),
    (10000, "$10,000.00"),
])
def test_pay_text_answers_all_three(value, expected):
    assert gp.pay_text(value) == expected


@pytest.mark.parametrize("cents,expected", [
    (None, "TBD"), ("", "TBD"), (0, "$0.00"),
    (20000, "$200.00"), (1000000, "$10,000.00"), (50, "$0.50"),
])
def test_pay_text_cents_answers_all_three(cents, expected):
    assert gp.pay_text_cents(cents) == expected


@pytest.mark.parametrize("args,expected", [
    ((None, None), None),
    ((None, 200), 200),
    # The fault that cost money: a slot's real ZERO must WIN over a later
    # figure, or a free opener is advertised at the headliner's rate.
    ((0, 200), 0),
    ((0.0, None), 0.0),
    ((200, 0), 200),
    (("", 0), 0),
    (("abc", 150), 150),
])
def test_first_stated_prefers_an_earlier_zero_over_a_later_figure(args, expected):
    assert gp.first_stated(*args) == expected


def test_the_frontend_formatter_matches_the_backend_one():
    """`window.gfPayText` is the JS half. Executed, not grepped: a source
    assertion let a `Number(x) || 0` mutant survive once already."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    probe = r"""
      const fs = require('fs');
      const src = fs.readFileSync('app/static/js/api-globals.js', 'utf8');
      const grab = (n) => {
        const i = src.indexOf('function ' + n);
        if (i < 0) { console.error(n + ' is gone'); process.exit(2); }
        return src.slice(i, src.indexOf('\n  }', i) + 4);
      };
      const m = src.match(/var GF_PAY_TBD = '([^']+)'/);
      const f = new Function('var GF_PAY_TBD=' + JSON.stringify(m[1]) + ';'
        + grab('gfPayText') + grab('gfPayTextCents') + grab('gfFirstStated')
        + ';return {t: gfPayText, c: gfPayTextCents, s: gfFirstStated};')();
      const vals = [null, undefined, '', 'abc', 0, 200, 200.5, 10000];
      console.log(JSON.stringify({
        word: m[1],
        text: vals.map(f.t),
        cents: [null, 0, 20000, 1000000].map(f.c),
        stated: [f.s(null, null), f.s(null, 200), f.s(0, 200), f.s(200, 0)],
      }));
    """
    res = subprocess.run(["node", "-e", probe], capture_output=True,
                         text=True, timeout=60, cwd=str(ROOT))
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)

    assert got["word"] == gp.PAY_TBD
    # Same answers as `pay_text`, value for value.
    assert got["text"] == [gp.PAY_TBD, gp.PAY_TBD, gp.PAY_TBD, gp.PAY_TBD,
                           "$0.00", "$200.00", "$200.50", "$10,000.00"]
    assert got["cents"] == [gp.PAY_TBD, "$0.00", "$200.00", "$10,000.00"]
    assert got["stated"] == [None, 200, 0, 200]


# ── the contract: a signed document ───────────────────────────────────

def _contract_pay(gig, slot=None, lineup=None):
    """Drive the real `_get_effective_pay_str` with the two lookups stubbed."""
    from backend.routes import contracts as C
    seq = [slot, None]          # the slot row, then the override row

    class D:
        def execute(self, *a, **k):
            self.v = seq.pop(0) if seq else None
            return self

        def mappings(self):
            return self

        def first(self):
            return self.v

    return C._get_effective_pay_str(D(), gig, venue_id=1, artist_id=1,
                                    lineup=lineup)


LADDERED = {"artist_type": "Live Band", "band_formats": "Solo,Full Band",
            "pay_solo": 30000, "pay_duo": None, "pay_trio": None,
            "pay_full_band": 80000}


@pytest.mark.parametrize("name,gig,slot,lineup,expected", [
    ("nothing set", {"id": 1, "pay": None}, None, None, "TBD"),
    ("charity night", {"id": 1, "pay": 0}, None, None, "$0.00"),
    ("a figure", {"id": 1, "pay": 200}, None, None, "$200.00"),
    # Laddered, no lineup threaded -- which is what THREE of the five call
    # sites do, including the two whose body gets stored and signed. This
    # said "$0" while the preview said "$800.00".
    ("laddered, no lineup", {"id": 1, "pay": None, **LADDERED}, None, None,
     "$300.00 – $800.00"),
    ("laddered, Full Band", {"id": 1, "pay": None, **LADDERED}, None,
     "Full Band", "$800.00"),
    ("laddered, unpriced rung", {"id": 1, "pay": None, **LADDERED}, None,
     "Duo", "TBD"),
    # The multi-slot fault: the body read `gig["pay"]` only, and
    # `update_gig` derives that as MAX(slot.pay) -- the HEADLINER's fee on
    # the OPENER's contract.
    ("opener's own figure wins", {"id": 1, "pay": 400}, {"pay": 150}, None,
     "$150.00"),
    ("opener's own ZERO wins", {"id": 1, "pay": 400}, {"pay": 0}, None,
     "$0.00"),
])
def test_the_contract_states_the_right_figure(name, gig, slot, lineup,
                                              expected):
    assert _contract_pay(gig, slot, lineup) == expected, name


def test_no_contract_path_can_print_a_bare_dollar_zero():
    """`"$0"` was the old answer for BOTH an absent figure and a real zero,
    in a document somebody signs. It also disagreed with every other pay
    figure in the product, which carries two decimals."""
    src = (ROOT / "backend/routes/contracts.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    assert 'return "$0"' not in code, (
        "a contract path still prints a bare $0")


# ── the blast ─────────────────────────────────────────────────────────

def test_the_blast_slot_cell_answers_all_three():
    """`_build_slots_html_for_scheduler` is the per-slot Pay row in every
    open-gig / reminder / cancellation blast."""
    import backend.scheduler as sch

    class Cur:
        def __init__(self, rows):
            self.rows = rows

        def execute(self, *a, **k):
            return self

        def fetchall(self):
            return self.rows

        def fetchone(self):
            return None

    def cell(slot_pay, gig_pay):
        row = ('19:00', '21:00', slot_pay, 'DJ', None, None, 'flat', 0, 0)
        html = sch._build_slots_html_for_scheduler(
            Cur([row]), 1, gig_pay, 'DJ', None, None)
        return re.findall(r'(TBD|\$[\d,]+\.\d\d)', html or '')

    assert cell(None, None) == [gp.PAY_TBD]
    assert cell(None, 200) == ["$200.00"]
    assert cell(0, None) == ["$0.00"]
    # The two-fault chain: a slot's zero must not fall through to the gig.
    assert cell(0, 200) == ["$0.00"]
    assert cell(150, 400) == ["$150.00"]


def test_all_three_template_renderers_eat_the_dollar_before_TBD():
    """Every gig template writes the "$" itself ("${{pay}}"), so a TBD
    value must consume it. There are THREE renderers and only one had the
    rule -- so teaching a sender in `scheduler.py` or `payout_scheduler.py`
    to answer TBD would have mailed "$TBD"."""
    from backend.email_service import EmailService
    import backend.payout_scheduler as ps
    import backend.scheduler as sch

    body = '<td>${{pay}}</td><td>{{pay}}</td><td>${{total}}</td>'
    svc = EmailService.__new__(EmailService)
    renderers = {
        "email_service": lambda v: svc.render_template(body, v),
        "scheduler": lambda v: sch.render_template(body, v),
        "payout_scheduler": lambda v: ps._render_vars("s", body, v)[1],
    }
    for name, render in renderers.items():
        out = render({"pay": gp.PAY_TBD, "total": "50.00"})
        assert "$TBD" not in out, f"{name}: {out}"
        assert out.count(gp.PAY_TBD) == 2, f"{name}: {out}"
        assert "$50.00" in out, f"{name}: an unrelated figure lost its sign"
        # A figure, and a real zero, keep their sign.
        assert "$200.00" in render({"pay": "200.00", "total": "1.00"})
        assert "$0.00" in render({"pay": "0.00", "total": "1.00"})


# ── the gig modal ─────────────────────────────────────────────────────

def test_the_modal_sends_null_for_an_unpriced_rung():
    """`gig-modal.js` has had a `cents === null` branch since the day
    before; it was dead code because the server built the ladder with
    `base_pay_cents`, which ends in `float(flat or 0)` and must. So the
    modal printed "$0.00" under three lineups one click from a blast that
    said TBD about the same gig."""
    src = (ROOT / "backend/routes/gig_modal.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    assert "base_pay_cents" not in code, (
        "the modal still prices a rung through the charge-path resolver")
    assert code.count("rung_cents_or_none") == 2, (
        "both the slot-level and gig-level ladders must use the display "
        "resolver")

    gig = {"pay": None, "artist_type": "Live Band",
           "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_solo": None, "pay_duo": None, "pay_trio": None,
           "pay_full_band": 50000}
    sent = [(l, gp.rung_cents_or_none(gig, l))
            for l in gp.accepted_lineups(gig)]
    assert sent == [("Solo", None), ("Duo", None), ("Trio", None),
                    ("Full Band", 50000)], sent


# ── a booked night's settled span ─────────────────────────────────────

def test_a_free_act_appears_in_the_settled_span():
    """`if v > 0` dropped a booked slot that settled at zero, so a fully
    booked $0 + $200 night reported "$200.00" and the free act vanished
    from the gig's own summary."""
    def sl(pay):
        return {"status": "booked", "artist_id": 1, "pay": pay,
                "booked_lineup": "Solo"}

    assert gp.settled_pay_text({"pay": 200},
                               [sl(0), sl(200)]) == "$0.00 – $200.00"
    assert gp.settled_pay_text({"pay": 200}, [sl(0)]) == "$0.00"
    assert gp.settled_pay_text({"pay": 200},
                               [sl(150), sl(200)]) == "$150.00 – $200.00"
    # Every booked slot unpriced: still None, so the caller keeps its own
    # answer rather than being handed a span built from nothing.
    assert gp.settled_pay_text({"pay": 200}, [sl(None), sl(None)]) is None


# ── the band ledger ───────────────────────────────────────────────────

def test_the_band_ledger_reads_the_column_that_exists(db):
    """`gig_slots` has `booked_lineup`, not `lineup`. The query is
    `SELECT *`, so the wrong key was simply absent and `.get` returned
    None -- CLAUDE.md's named trap. `settled_pay_cents` then fell through
    to the gig's published base, so the ledger divided the GIG's figure
    instead of the rung the artist was booked at."""
    cols = [r[1] for r in db.execute(text("PRAGMA table_info(gig_slots)"))]
    assert "booked_lineup" in cols
    assert "lineup" not in cols, (
        "a `lineup` column now exists -- re-check which one the ledger wants")

    src = (ROOT / "backend/routes/band_splits.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    assert '.get("lineup")' not in code, (
        "the band ledger still reads a column that does not exist")
    assert '.get("booked_lineup")' in code

    # And the figure it changes: a full band booked at the $400 rung on a
    # gig whose published base is $300.
    gig = {"id": 1, "pay": 300, "artist_type": "Live Band",
           "band_formats": "Solo,Full Band", "pay_solo": 20000,
           "pay_duo": 20000, "pay_trio": 30000, "pay_full_band": 40000}
    slot = {"pay": 400, "booked_lineup": "Full Band", "status": "booked",
            "artist_id": 1}
    assert gp.base_pay_cents(gig, "Full Band", slot_row=slot) == 40000
    # With NO lineup the answer is the gig's published base (30000), and
    # that is correct -- it is the 2026-11-17 rule: on a booked slot of a
    # laddered gig, `slot.pay` is the settled figure and no longer a base
    # to fall back on. Which is exactly why reading the right column
    # matters: the lineup is the only thing that recovers the rung.
    assert gp.base_pay_cents(gig, None, slot_row=slot) == 30000


# ── the iCal feeds ────────────────────────────────────────────────────

def test_the_ical_feeds_always_state_a_pay_line():
    """Three gates read `> 0` or compared a FORMATTED string to "$0.00",
    so a calendar subscriber saw no Pay line at all on a charity night or
    an unpriced one -- and could not tell which."""
    src = (ROOT / "backend/routes/gigs.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    assert 'pay_str != "$0.00"' not in code, (
        "a feed still decides whether a figure exists by string-comparing "
        "its own formatted output")
    assert 'float(pay_probe["pay"]) > 0' not in code
    assert 'float(probe.get("pay") or 0) > 0' not in code


# ── /effective-pay ────────────────────────────────────────────────────

def test_effective_pay_can_say_nothing_is_set():
    """The endpoint returned `round(float(None or 0), 2)` = 0.0, so the
    pending-approval modal showed "$0.00" -- and OVERWROTE the client's
    own correct "Not specified" to do it."""
    src = (ROOT / "backend/routes/gigs.py").read_text()
    assert 'return {"pay": None}' in src, (
        "/effective-pay must be able to report that no figure is set")
    # The client's guard is what keeps TBD on screen when it does.
    js = (ROOT / "app/static/js/venue.create-gigs.js").read_text()
    assert "if (pd.pay != null) {" in js


# ── the two survivors from the first mutation pass ────────────────────
#
# Both were cases where I asserted on SOURCE TEXT and a mutant that
# introduced a NEW gate shape left my pattern intact. A grep can only
# refuse the coercion it has seen; these drive the code.

def test_effective_pay_behaviorally_reports_an_absence(db):
    """`/api/gigs/{id}/effective-pay`, driven. The grep above only checks
    that `return {"pay": None}` is still written; a mutant that disabled
    the `if` in front of it survived, because the line was still there."""
    import types
    from backend.routes import gigs as gigs_routes

    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(9940, 'E', 'P', 'effpay@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (9940, 9940, 'Eff Pay Room')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, status,
                              is_multi_slot, is_draft, artist_type)
                       VALUES (9941, 9940, '2099-09-09', NULL, 'open', 1, 0,
                               'Live Band'),
                              (9942, 9940, '2099-09-10', 0,    'open', 1, 0,
                               'Live Band'),
                              (9943, 9940, '2099-09-11', 200,  'open', 1, 0,
                               'Live Band')"""))
    db.commit()
    user = types.SimpleNamespace(id=9940, is_admin='false')

    # Nothing set -> null, so the client can keep saying TBD.
    assert gigs_routes.get_gig_effective_pay(
        9941, artist_id=None, user=user, db=db) == {"pay": None}
    # A charity night is a figure and reports as one.
    assert gigs_routes.get_gig_effective_pay(
        9942, artist_id=None, user=user, db=db) == {"pay": 0.0}
    assert gigs_routes.get_gig_effective_pay(
        9943, artist_id=None, user=user, db=db) == {"pay": 200.0}


def test_the_private_ical_feed_states_a_pay_line_for_every_state(db):
    """The venue feed, driven end to end. Three gates used to suppress the
    Pay line -- two on `> 0` and one by string-comparing the formatter's
    own output to "$0.00" -- so a subscriber saw nothing at all on a
    charity night and on an unpriced one, and could not tell them apart.

    Driven because a mutant that re-added a DIFFERENT gate shape survived
    the source assertions above."""
    import types
    from backend.routes import gigs as gigs_routes

    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(9950, 'I', 'Cal', 'ical@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "city, state) VALUES "
                    "(9950, 9950, 'iCal Room', 'Shawnee', 'OK')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                              end_time, pay, status, is_multi_slot, is_draft,
                              artist_type, title) VALUES
                       (9951, 9950, '2099-10-01', '19:00', '22:00', NULL,
                        'open', 1, 0, 'Live Band', 'Unpriced Night'),
                       (9952, 9950, '2099-10-02', '19:00', '22:00', 0,
                        'open', 1, 0, 'Live Band', 'Charity Night'),
                       (9953, 9950, '2099-10-03', '19:00', '22:00', 200,
                        'open', 1, 0, 'Live Band', 'Paid Night')"""))
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number, pay,
                              start_time, end_time, status, artist_type)
                       VALUES (9951, 9951, 1, NULL, '19:00', '22:00', 'open',
                               'Live Band'),
                              (9952, 9952, 1, 0,    '19:00', '22:00', 'open',
                               'Live Band'),
                              (9953, 9953, 1, 200,  '19:00', '22:00', 'open',
                               'Live Band')"""))
    db.commit()
    user = types.SimpleNamespace(id=9950, is_admin='false')

    res = gigs_routes.venue_ical(9950, token=None, user=user, db=db)
    body = res.body.decode() if hasattr(res, "body") else str(res)
    # Unfold the 75-octet line wrapping before looking for anything.
    body = body.replace("\r\n ", "").replace("\n ", "")

    assert "Unpriced Night" in body and "Charity Night" in body, body[:400]
    # One Pay line per event, and each says which state it is.
    assert gp.PAY_TBD in body, (
        "the unpriced night has no Pay line, so a subscriber cannot tell it "
        "from a charity night")
    assert "$0.00" in body, "the charity night's Pay line is missing"
    assert "$200.00" in body


def test_the_private_artist_ical_feed_states_a_pay_line_too(db):
    """The ARTIST's private feed, which is where the surviving mutant lived.

    The venue-feed test above drives a different function, and that is
    exactly how a mutant that re-gated this one survived: two feeds, two
    copies of the same Pay line, and a test for one of them. The private
    artist feed is the one that carries pay at all -- `artist_ical_public`
    deliberately carries none."""
    import types
    from backend.routes import gigs as gigs_routes

    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(9960, 'A', 'Cal', 'aical@example.com', 'x', 'false'), "
                    "(9961, 'V', 'Cal', 'vical@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, city, "
                    "state, artist_type) VALUES "
                    "(9960, 9960, 'Cal Act', 'Shawnee', 'OK', 'Live Band')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "city, state) VALUES "
                    "(9961, 9961, 'Cal Room', 'Shawnee', 'OK')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, artist_id, date,
                              start_time, end_time, pay, status, is_multi_slot,
                              is_draft, artist_type, title) VALUES
                       (9961, 9961, 9960, '2099-11-01', '19:00', '22:00', NULL,
                        'booked', 0, 0, 'Live Band', 'Unpriced Booking'),
                       (9962, 9961, 9960, '2099-11-02', '19:00', '22:00', 0,
                        'booked', 0, 0, 'Live Band', 'Free Booking'),
                       (9963, 9961, 9960, '2099-11-03', '19:00', '22:00', 200,
                        'booked', 0, 0, 'Live Band', 'Paid Booking')"""))
    # The feed also merges self-reported dates; the fixture schema does
    # not carry that table, and its absence is not what this test is about.
    db.execute(text("""CREATE TABLE IF NOT EXISTS artist_external_gigs (
                         id INTEGER PRIMARY KEY, artist_id INTEGER,
                         venue_name TEXT, venue_address TEXT, venue_city TEXT,
                         venue_state TEXT, date TEXT, start_time TEXT,
                         end_time TEXT, notes TEXT)"""))
    db.commit()
    user = types.SimpleNamespace(id=9960, is_admin='false')

    res = gigs_routes.artist_ical(9960, token=None, user=user, db=db)
    body = res.body.decode() if hasattr(res, "body") else str(res)
    body = body.replace("\r\n ", "").replace("\n ", "")

    assert "Unpriced Booking" in body and "Free Booking" in body, body[:400]
    assert gp.PAY_TBD in body, (
        "the unpriced booking has no Pay line in the artist's own feed")
    assert "$0.00" in body, "the free booking's Pay line is missing"
    assert "$200.00" in body


# ── Default Pay: one box, and blank is an answer ──────────────────────

def test_default_pay_is_one_box_on_all_three_surfaces():
    """2026-11-20, the owner: *"should we do the same with Default Pay,
    combine the dollar and cents?"*

    It was the only split pay field left -- the nine Pay by Lineup cells
    and the slot pay pill on the calendar are each a single input -- and
    the split also made "blank" un-expressible: dollars empty with cents
    "00" is not blank, so TBD could not be said at all."""
    surfaces = {
        "venue-edit": ("app/venue-edit.html", "default_pay_amount"),
        "signup": ("app/signup-new.html", "venueDefaultPayAmount"),
        "add-venue modal": ("app/user-profile.html",
                            "modal_venueDefaultPayAmount"),
    }
    for name, (rel, new_id) in surfaces.items():
        html = (ROOT / rel).read_text()
        assert new_id in html, f"{name}: the single Default Pay box is gone"
        for old in ("default_pay_cents\"", "DefaultPayCents",
                    "default_pay_dollars\"", "DefaultPayDollars"):
            assert old not in html, f"{name}: still has a split input ({old})"
        # The placeholder is the word, so an empty box says what empty means.
        i = html.index(new_id)
        window = html[i:i + 400]
        assert 'placeholder="TBD"' in window, f"{name}: {window[:160]}"


def test_a_pay_box_accepts_at_most_two_decimals():
    """The owner: *"all of the Pay by Lineup text boxes are just one text
    box, make sure user can only enter two digits after decimal."* They
    were `inputmode="decimal"` with no limit, so "200.555" was accepted and
    then stored rounded -- the venue typed one figure and the gig carried
    another.

    One helper, `window.gfMoneyInput`, shared by the nine rate-card cells,
    Default Pay on all three surfaces, and nothing else -- so there is one
    definition of what a pay box accepts."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    probe = r"""
      const fs = require('fs');
      const src = fs.readFileSync('app/static/js/api-globals.js', 'utf8');
      const grab = (n) => {
        const i = src.indexOf('function ' + n);
        if (i < 0) { console.error(n + ' is gone'); process.exit(2); }
        return src.slice(i, src.indexOf('\n  }', i) + 4);
      };
      const f = new Function(grab('gfMoneyInput') + grab('gfMoneyBlur')
        + ';return function(v){ var el = {value: v};'
        + ' gfMoneyInput(el); var typed = el.value;'
        + ' gfMoneyBlur(el); return [typed, el.value]; };')();
      const vals = ['', '200', '200.5', '200.555', '200.5555', 'abc',
                    '1x2', '..', '10000', '10000.99', '0', '200..5',
                    '1,200.07', '-50'];
      const out = {};
      vals.forEach(function (v) { out[v] = f(v); });
      console.log(JSON.stringify(out));
    """
    res = subprocess.run(["node", "-e", probe], capture_output=True,
                         text=True, timeout=60, cwd=str(ROOT))
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)

    # At most two decimals, as typed.
    assert got["200.555"][0] == "200.55", got["200.555"]
    assert got["200.5555"][0] == "200.55", got["200.5555"]
    # One decimal point only.
    assert got["200..5"][0] == "200.5", got["200..5"]
    # EMPTY STAYS EMPTY -- blank means TBD, so a formatter that refuses to
    # leave the box empty takes the state away.
    assert got[""][0] == "" and got[""][1] == "", got[""]
    assert got["abc"][0] == "", got["abc"]
    # A real zero survives; it is a figure.
    assert got["0"][1] == "0", got["0"]
    # Commas are for reading: in on blur, stripped as typed.
    assert got["10000"][1] == "10,000", got["10000"]
    assert got["1,200.07"][1] == "1,200.07", got["1,200.07"]
    # Nothing negative gets through -- the minus is not a digit or a dot.
    assert got["-50"][0] == "50", got["-50"]


def test_the_default_pay_hint_reads_like_the_rest_of_the_page():
    """The owner: *"make this text look the same as the other text on page
    in parenthesis, smaller font, darker."* It was a standalone
    `.description`, and that rule was scoped to `.section-header-row` only
    -- so it rendered as full-size upright body text while every other note
    on the page was small, italic and muted."""
    html = (ROOT / "app/venue-edit.html").read_text()
    # The rule now covers a standalone one inside a card.
    i = html.index(".content-card .description")
    rule = html[i:html.index("}", i)]
    assert "font-size: 0.75rem" in rule, rule
    assert "font-style: italic" in rule, rule
    assert "var(--text-gray)" in rule, rule
    # And the hint itself is parenthesised with no bold, like its neighbours.
    j = html.index("Leave blank and new gigs open as TBD")
    hint = html[j - 60:j + 220]
    assert 'class="description">(' in hint, hint
    assert "<strong>" not in hint, hint


def test_a_cleared_default_pay_actually_clears(db):
    """2026-11-20, the owner: *"default pay on venue edit not saving blank.
    defaulting to 0.00"*

    The autosave's UPDATE is built from `COALESCE(:x, x)`, where NULL means
    "this field was not submitted" -- so a cleared box reached the column as
    NULL and the COALESCE kept the stored figure. Blank is a real answer
    now, so these two columns use the `_set` flag + CASE that the arrival
    fields and `notes_to_artists` already use for exactly this.

    Driven through the real route, because the defect was in the SQL and a
    source assertion would have passed on the old statement too."""
    import types
    from backend.routes import venues as venues_routes

    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(9980, 'D', 'P', 'clearpay@example.com', 'x', 'false')"))
    db.execute(text("""INSERT OR IGNORE INTO venues
                          (id, user_id, venue_name, city, state,
                           default_pay_dollars, default_pay_cents)
                       VALUES (9980, 9980, 'Clear Pay Room', 'Shawnee', 'OK',
                               200, 50)"""))
    db.commit()
    user = types.SimpleNamespace(id=9980, is_admin='false')
    # A REAL Request: this endpoint carries `@limiter.limit("60/minute")`
    # and slowapi refuses anything that is not a
    # `starlette.requests.Request` -- and it reads it POSITIONALLY, because
    # its `kwargs.get("request", args[idx] ...)` default is evaluated
    # eagerly. Both facts cost a round trip here; `test_draft_gigs.py:350`
    # records the same lesson.
    from starlette.requests import Request as _SReq
    req = _SReq({
        "type": "http", "method": "PUT", "path": "/api/venues/9980",
        "headers": [], "query_string": b"", "client": ("127.0.0.1", 0),
        "app": types.SimpleNamespace(state=types.SimpleNamespace()),
    })

    def read():
        return dict(db.execute(text("""SELECT default_pay_dollars AS d,
                                              default_pay_cents AS c
                                         FROM venues WHERE id = 9980""")
                               ).mappings().first())

    assert read() == {"d": 200, "c": 50}

    # An edit that says nothing about pay must leave it alone -- that is
    # what the COALESCE was protecting, and the fix must not break it.
    venues_routes.update_venue(9980, {"description": "unrelated"}, req,
                               user=user, db=db)
    assert read() == {"d": 200, "c": 50}, "an unrelated edit changed the pay"

    # A figure saves, cents intact.
    venues_routes.update_venue(9980, {"default_pay": "300.07"}, req,
                               user=user, db=db)
    assert read() == {"d": 300, "c": 7}, read()

    # A typed ZERO is a figure: a free standing rate.
    venues_routes.update_venue(9980, {"default_pay": "0"}, req,
                               user=user, db=db)
    assert read() == {"d": 0, "c": 0}, read()

    # And BLANK clears both columns -- the reported bug.
    venues_routes.update_venue(9980, {"default_pay": ""}, req,
                               user=user, db=db)
    assert read() == {"d": None, "c": None}, (
        "a cleared Default Pay did not reach the column -- the COALESCE "
        "kept the old figure")

    # Which is what the gig editor reads, so new slots open TBD.
    assert gp.default_pay_cents(db, 9980) is None


# ── Activity Center: Approve / Deny on a preferred-status request ─────

def test_the_preferred_approve_deny_buttons_report_what_happened():
    """2026-11-20, the owner: *"venue-create-gigs page, Activity Center, not
    sure Approve/Deny buttons work on artist asking for preferred status."*

    They did nothing visible. Four silent exits per handler, and the one
    that fired in production was a `preferred_request` notification whose
    `preferred_artists` row no longer exists (notification 1613): the
    lookup came back empty, `if (artist && artist.preferred_id)` was false,
    and the click ended with nothing on screen.

    The worst of the four was different though -- the approve/deny PUT's
    response was never read, so a FAILED approval still deleted the
    notification and reloaded. The request vanished as though handled.

    Driven under jsdom because every one of those is a path, not a string:
    `tests/js/preferred_buttons_dom.js`."""
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = pathlib.Path("tests/js/preferred_buttons_dom.js")
    assert script.exists()
    res = subprocess.run(["node", str(script)], capture_output=True,
                         text=True, timeout=120)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        pytest.skip("jsdom not installed (npm install jsdom)")
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-2000:]
    # The two cases that matter most, named, so a thinned suite shows up
    # here rather than passing quietly.
    assert "the notification is NOT deleted" in res.stdout
    assert "the venue is TOLD, not left guessing" in res.stdout


def test_neither_preferred_handler_can_fail_silently():
    """The shape to refuse, not just today's instance: a handler that reads
    `response.ok` or finds a row and then has no `else`. Both now go
    through one `_resolvePreferred`, which uses the house
    `apiGetSafe`/`apiPutSafe` helpers -- the ones CLAUDE.md names because
    they surface FastAPI's `detail` instead of a generic message."""
    import pathlib
    js = pathlib.Path("app/static/js/activity-center.js").read_text()
    code = "\n".join(l for l in js.split("\n")
                     if not l.strip().startswith("//")
                     and not l.strip().startswith("*")
                     and not l.strip().startswith("/*"))

    # One path, not two copies.
    assert code.count("_resolvePreferred(artistId, venueId") >= 2, (
        "approve and deny must share one path")
    assert "apiPutSafe" in code and "apiGetSafe" in code, (
        "the preferred handlers must use the error-surfacing helpers")
    # Every exit reports. The old code had a bare `catch` that only logged.
    body = code[code.index("async _resolvePreferred"):]
    body = body[:body.index("\n  async _dropPreferred")]
    assert body.count("showResultModal") >= 3, (
        "each exit from _resolvePreferred must tell the venue something; "
        "found " + str(body.count("showResultModal")))
    # And the PUT is awaited before anything is deleted.
    assert body.index("apiPutSafe") < body.index("_dropPreferredRequest"), (
        "the notification must not be cleared before the PUT is known to "
        "have succeeded -- that is what made a failed approval look handled")
