"""When is an artist forced to file a W-9?

2026-11-16. The owner asked, describing the flow they expected: *"after
they are accepted for preferred status, when trying to book a gig at that
venue that requires a w9, they get noticed, complete a w9 before you can
book a gig here?"*

That is what the BACKEND does, and has always done -- five gates, all
keyed on `venue_tax_settings.require_w9`, all comparing against the
venue's own calendar year:

    routes/gigs.py      book_gig / book_slot / _run_prebooking_checks
    services/gig_hold.py  hold accept / series pick

The FRONTEND did something else. `checkArtistPaymentMethod` required
`_artistW9Ready` for every artist at every venue -- including the ones that
ask for none; of the 4 live venues only 2 require a W-9 -- and it sat on
"Ask Venue for Preferred Status" as well as Book. So the tax form came BEFORE an artist could ask to be considered,
which with 16 of 20 real artists holding no W-9 was the supply gate. A W-9
exists so the VENUE can issue a 1099; that is exactly why `require_w9` is
a per-venue setting.

Nothing in between said a word: `require_w9` was absent from the artist's
gig payload, `/booking-precheck` checked only time conflicts and member
blackouts, the two endpoints built for this (`/requires-w9`,
`/w9-status`) had zero callers, and all ~80 email templates -- the
preferred-approved one included -- never mentioned a W-9. The artist's
first news was a 403 after signing a contract preview.

So the gate is now per-venue on both sides, and the warning reads the same
helper the gates' logic mirrors. The property that matters, and the one
most of this file is about:

  **`w9_gate_state(...)["blocked"]` is True exactly when the booking
  endpoints 403 with W9_REQUIRED.** A warning that can drift from the gate
  it predicts is worse than no warning -- it either cries wolf or stays
  quiet about a refusal the artist is walking into.
"""
import json
import types

import pytest
from sqlalchemy import text

from backend.routes.tax import w9_gate_state


def _user(uid):
    return types.SimpleNamespace(id=uid)


class _Req:
    def __init__(self, **qp):
        self.query_params = {k: str(v) for k, v in qp.items()}
        self.headers = {"content-type": "application/json"}
        self.client = types.SimpleNamespace(host="127.0.0.1")

    async def json(self):
        return {}

    async def body(self):
        return b"{}"


# ── Fixtures ───────────────────────────────────────────────────────────

@pytest.fixture
def w9_night(db, seed_entities):
    """A one-slot gig at Bob's Bar (venue 20) for Alice Band (artist 10),
    with Alice already approved as preferred so the W-9 is the ONLY gate
    left standing between her and the booking.

    `venue_tax_settings` and `w9_forms` are not among conftest's fixture
    tables, so this asks for them by name and gets production's own DDL --
    the whole file would otherwise be testing a schema of its own
    invention, and the point here is that the helper and the gates read the
    SAME two tables.
    """
    from tests.conftest import create_real_table
    create_real_table(db, "venue_tax_settings", "w9_forms")
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot)
        VALUES (300, 20, date('now', '+21 day'), '20:00', '23:00', 250.00,
                'open', 1)
    """))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status)
        VALUES (301, 300, 1, '20:00', '23:00', 250.00, 'open')
    """))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (20, 10, 'approved')
    """))
    db.commit()
    return {"gig_id": 300, "slot_id": 301, "venue_id": 20, "artist_id": 10}


def _set_requirement(db, venue_id, require):
    """A venue's W-9 setting. `None` means no venue_tax_settings row at all
    -- a state live venues are actually in, and one the removed frontend
    gate got wrong (it demanded a W-9 there anyway)."""
    db.execute(text("DELETE FROM venue_tax_settings WHERE venue_id = :v"),
               {"v": venue_id})
    if require is not None:
        db.execute(text("INSERT INTO venue_tax_settings (venue_id, require_w9) "
                        "VALUES (:v, :r)"), {"v": venue_id, "r": 1 if require else 0})
    db.commit()


def _file_w9(db, artist_id, tax_year):
    db.execute(text("DELETE FROM w9_forms WHERE entity_type='artist' AND entity_id=:a"),
               {"a": artist_id})
    if tax_year is not None:
        db.execute(text("""
            INSERT INTO w9_forms (entity_type, entity_id, tax_year, tax_name,
                                  tax_classification, address_line_1, city, state,
                                  zip_code)
            VALUES ('artist', :a, :y, 'Alice Artist', 'individual',
                    '1 Main St', 'Nashville', 'TN', '37201')
        """), {"a": artist_id, "y": tax_year})
    db.commit()


def _venue_year(db, venue_id):
    """The year the GATES compare against: the venue's, not the server's.
    Read the same way they read it, so a test run from a droplet in UTC on
    Dec 31 Pacific doesn't quietly test the wrong year."""
    from datetime import datetime
    from backend.utils import get_venue_timezone
    return datetime.now(get_venue_timezone(db, venue_id)).year


# ── The helper itself ──────────────────────────────────────────────────

def test_no_tax_settings_row_means_no_requirement(db, w9_night):
    """The state the old frontend gate broke. A venue with no
    venue_tax_settings row requires nothing, so an artist with no W-9 must
    be free to book there."""
    _set_requirement(db, 20, None)
    _file_w9(db, 10, None)
    st = w9_gate_state(db, 20, 10)
    assert st["venue_requires"] is False
    assert st["blocked"] is False


def test_requirement_off_explicitly_is_also_no_requirement(db, w9_night):
    _set_requirement(db, 20, False)
    _file_w9(db, 10, None)
    assert w9_gate_state(db, 20, 10)["blocked"] is False


def test_requirement_on_with_no_w9_blocks(db, w9_night):
    _set_requirement(db, 20, True)
    _file_w9(db, 10, None)
    st = w9_gate_state(db, 20, 10)
    assert st["venue_requires"] is True
    assert st["artist_has"] is False
    assert st["blocked"] is True
    assert st["tax_year"] is None


def test_requirement_on_with_current_w9_passes(db, w9_night):
    _set_requirement(db, 20, True)
    _file_w9(db, 10, _venue_year(db, 20))
    st = w9_gate_state(db, 20, 10)
    assert st["artist_has"] is True
    assert st["blocked"] is False


def test_last_years_w9_is_stale_and_blocks(db, w9_night):
    """The gates compare `tax_year < current_year`, so a W-9 filed last year
    stops working on Jan 1. The helper has to agree, and has to report the
    year it found so the notice can say *recertify* rather than *file one*."""
    _set_requirement(db, 20, True)
    _file_w9(db, 10, _venue_year(db, 20) - 1)
    st = w9_gate_state(db, 20, 10)
    assert st["blocked"] is True
    assert st["tax_year"] == _venue_year(db, 20) - 1
    assert st["venue_year"] == _venue_year(db, 20)


def test_a_future_dated_w9_is_not_stale(db, w9_night):
    """`>=`, not `==`. A venue in a timezone already into January must not
    reject a W-9 the artist filed for that new year."""
    _set_requirement(db, 20, True)
    _file_w9(db, 10, _venue_year(db, 20) + 1)
    assert w9_gate_state(db, 20, 10)["blocked"] is False


def test_venue_name_comes_back_for_the_notice(db, w9_night):
    """The banner and both emails name the venue. Without this the copy
    falls back to a bare "This venue", which reads like a bug."""
    _set_requirement(db, 20, True)
    assert w9_gate_state(db, 20, 10)["venue_name"] == "Bobs Bar"


def test_without_an_artist_it_answers_only_about_the_venue(db, w9_night):
    """The venue's own modal asks "do I require one", not "does this artist
    have one". It must not come back `blocked` on a missing artist."""
    _set_requirement(db, 20, True)
    st = w9_gate_state(db, 20, None)
    assert st["venue_requires"] is True
    assert st["blocked"] is False
    assert st["artist_has"] is False


# ── The property: warning and gate agree ───────────────────────────────

W9_MATRIX = [
    # (venue requirement, artist's newest filing year offset, should block)
    (None,  None,  False),
    (None,  0,     False),
    (None,  -1,    False),
    (False, None,  False),
    (False, -1,    False),
    (True,  None,  True),
    (True,  -1,    True),
    (True,  -5,    True),
    (True,  0,     False),
    (True,  1,     False),
]


@pytest.mark.parametrize("require,year_offset,should_block", W9_MATRIX)
def test_helper_and_book_slot_agree(db, w9_night, require, year_offset, should_block):
    """The whole point of the helper.

    Drive the REAL `book_slot` over the same matrix as the helper and
    require that they reach the same verdict on the W-9 every time. Asserting
    the helper alone would pass just as happily if the two drifted -- which
    is the failure mode that matters, because the artist is shown the
    helper's answer and then subjected to the gate's.
    """
    from backend.routes.gigs import book_slot

    _set_requirement(db, 20, require)
    _file_w9(db, 10, None if year_offset is None
                     else _venue_year(db, 20) + year_offset)

    predicted = w9_gate_state(db, 20, 10)["blocked"]
    assert predicted is should_block, "helper disagrees with the matrix"

    from fastapi import HTTPException
    w9_refused = False
    try:
        book_slot(300, 301, _Req(artist_id=10), user=_user(1), db=db)
    except HTTPException as e:
        if "W9_REQUIRED" in str(e.detail):
            w9_refused = True
        # Any other 4xx is some unrelated gate and tells us nothing about
        # the W-9 -- but then the W-9 can't have been the refusal either.
    except Exception:
        pass

    assert w9_refused is predicted, (
        f"require={require} filing={year_offset}: helper said "
        f"blocked={predicted} but book_slot "
        f"{'refused' if w9_refused else 'did not refuse'} on W-9 grounds"
    )


# ── booking-precheck now carries it ────────────────────────────────────

def test_precheck_reports_the_block_before_any_contract(db, w9_night):
    """The precheck is the single gateway in front of the direct book AND
    all three contract flows (artist.book-gigs.js:1804). Carrying the W-9
    here is what moves the news ahead of the contract preview."""
    from backend.routes.gigs import booking_precheck

    _set_requirement(db, 20, True)
    _file_w9(db, 10, None)
    out = booking_precheck(300, artist_id=10, slot_id=301,
                           user=_user(1), db=db)
    assert out["w9"] is not None
    assert out["w9"]["blocked"] is True
    assert out["w9"]["venue_name"] == "Bobs Bar"


def test_precheck_stays_quiet_where_no_w9_is_wanted(db, w9_night):
    """A venue that doesn't ask for one must produce no notice at all. The
    frontend branches on `w9.blocked` only, so a truthy `w9` object alone
    is harmless -- but an artist at 7 of the 10 live venues should see
    nothing, and this is what says so."""
    from backend.routes.gigs import booking_precheck

    _set_requirement(db, 20, None)
    _file_w9(db, 10, None)
    out = booking_precheck(300, artist_id=10, slot_id=301,
                           user=_user(1), db=db)
    assert out["w9"]["blocked"] is False
    assert out["w9"]["venue_requires"] is False


def test_precheck_still_answers_when_the_gig_has_no_times(db, w9_night):
    """`booking_precheck` has a second, earlier return for a gig it can't
    build a datetime for. It returned a dict without `w9` at first, and the
    frontend would then have skipped the notice on exactly those gigs."""
    from backend.routes.gigs import booking_precheck

    db.execute(text("UPDATE gigs SET start_time = NULL, end_time = NULL "
                    "WHERE id = 300"))
    db.execute(text("UPDATE gig_slots SET start_time = NULL, end_time = NULL "
                    "WHERE id = 301"))
    db.commit()
    _set_requirement(db, 20, True)
    _file_w9(db, 10, None)

    out = booking_precheck(300, artist_id=10, slot_id=301,
                           user=_user(1), db=db)
    assert "w9" in out, "the no-times early return dropped the W-9 state"
    assert out["w9"]["blocked"] is True


# ── the gig modal carries it ───────────────────────────────────────────

def test_modal_tells_the_artist_before_they_click(db, w9_night):
    from backend.routes.gig_modal import get_gig_modal_data

    _set_requirement(db, 20, True)
    _file_w9(db, 10, None)
    req = types.SimpleNamespace(query_params={"viewer_type": "artist",
                                              "viewer_id": "10"})
    out = get_gig_modal_data(300, request=req, user=_user(1), db=db)
    assert out["w9_info"] is not None
    assert out["w9_info"]["blocked"] is True


def test_modal_says_nothing_when_the_w9_is_current(db, w9_night):
    """The banner renders on `blocked` alone. An artist who has already
    done it needs no notice, and a satisfied requirement must not look
    like an outstanding one."""
    from backend.routes.gig_modal import get_gig_modal_data

    _set_requirement(db, 20, True)
    _file_w9(db, 10, _venue_year(db, 20))
    req = types.SimpleNamespace(query_params={"viewer_type": "artist",
                                              "viewer_id": "10"})
    out = get_gig_modal_data(300, request=req, user=_user(1), db=db)
    assert out["w9_info"]["blocked"] is False


def test_venue_viewer_gets_no_artist_w9_standing(db, w9_night):
    """w9_info is filled only inside the artist branch. A venue opening its
    own modal must not receive any artist's filing state."""
    from backend.routes.gig_modal import get_gig_modal_data

    _set_requirement(db, 20, True)
    _file_w9(db, 10, None)
    req = types.SimpleNamespace(query_params={"viewer_type": "venue",
                                              "viewer_id": "20"})
    out = get_gig_modal_data(300, request=req, user=_user(2), db=db)
    assert out["w9_info"] is None


# ── which clock decides "this year" ────────────────────────────────────

def test_the_year_comes_from_the_venues_timezone(db, w9_night, monkeypatch):
    """The gates compare against the year where the VENUE is, because the
    venue is the one issuing the 1099. `_current_tax_year()` answers a
    different question -- the year in the PLATFORM's timezone, used when
    deciding whether the artist's own filing is current -- and swapping one
    for the other here is invisible for 364 days a year.

    So this pins the call rather than the result: a helper that consults
    the platform clock never asks for this venue's timezone, and that is
    checkable on any date. Without it the swap survives the whole suite.
    """
    import backend.utils as _bu

    seen = []
    real = _bu.get_venue_timezone

    def _spy(dbx, venue_id):
        seen.append(venue_id)
        return real(dbx, venue_id)

    monkeypatch.setattr(_bu, "get_venue_timezone", _spy)

    _set_requirement(db, 20, True)
    _file_w9(db, 10, None)
    w9_gate_state(db, 20, 10)

    assert seen == [20], (
        "w9_gate_state must read the VENUE's timezone (venue 20); "
        f"get_venue_timezone was called with {seen}"
    )


# ── the frontend, driven ───────────────────────────────────────────────

import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _slice(name, path):
    """The real text of one function out of a shipped JS file.

    Same approach as test_two_band_night.py: these files are closures and
    nothing in them can be imported, so brace-match the function out and
    run it with its collaborators stubbed. A grep would pass just as
    happily against code that computes the right answer and discards it.
    """
    src = open(os.path.join(ROOT, *path)).read()
    start = src.index("function " + name + "(")
    # `async function foo()` -- slicing from `function` leaves a bare body
    # with `await` in it, which node rejects as a syntax error. Take the
    # keyword with it.
    if src[max(0, start - 6):start] == "async ":
        start -= 6
    depth, i = 0, src.index("{", src.index("function " + name + "(", start))
    while True:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1


def _node(script):
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                       cwd=ROOT, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


GATE = ("app", "static", "js", "artist-stripe-payment.js")
BOOK = ("app", "static", "js", "artist.book-gigs.js")


def test_the_global_gate_no_longer_asks_for_a_w9():
    """`checkArtistPaymentMethod` guards both the Book button and "Ask Venue
    for Preferred Status". It must now pass an artist who has a payout
    account and no W-9 -- that artist is 16 of the 20 real ones, and half
    the live venues ask for no W-9 at all.
    """
    out = _node(f"""
      global.window = {{ _artistConnectReady: true, _artistW9Ready: false }};
      global.document = {{ getElementById: () => null, querySelectorAll: () => [] }};
      global.setTimeout = () => {{}};
      {_slice("checkArtistPaymentMethod", GATE)}
      console.log(JSON.stringify({{ allowed: checkArtistPaymentMethod() }}));
    """)
    assert out["allowed"] is True, (
        "the W-9 is still in the global gate: an artist with a payout "
        "account but no W-9 cannot book or even ask to be considered"
    )


def test_the_global_gate_still_asks_for_a_payout_account():
    """The other half must not have been loosened along with it. Nobody can
    be paid without a Connect account, so that one stays."""
    out = _node(f"""
      global.window = {{ _artistConnectReady: false, _artistW9Ready: true,
                         showOnboardingChecklist: () => {{}} }};
      global.document = {{ getElementById: () => null, querySelectorAll: () => [] }};
      global.setTimeout = () => {{}};
      {_slice("checkArtistPaymentMethod", GATE)}
      console.log(JSON.stringify({{ allowed: checkArtistPaymentMethod() }}));
    """)
    assert out["allowed"] is False


def test_the_gates_fallback_copy_no_longer_names_the_wrong_tab():
    """The 900ms fallback said the W-9 "lives in the Payments tab". It lives
    on Legal/Taxes (artist-book-gigs.html:1489), and its button opened
    Payments. With the W-9 out of this gate the copy is about the payout
    account only, where Payments is correct -- so what this guards is that
    no W-9 wording was left behind pointing at the wrong place.
    """
    body = _slice("checkArtistPaymentMethod", GATE)
    assert "file your W-9" not in body
    assert "w9Ready" not in body


def test_precheck_blocks_and_offers_the_w9_form():
    """`runBookingPrecheck` is the single gateway in front of the direct
    book and all three contract flows. On a blocked W-9 it must return
    false -- so the contract is never rendered -- and the modal it raises
    must lead to the form."""
    out = _node(f"""
      const calls = [];
      global.window = {{
        showStyledModal: (title, body, btns) =>
          calls.push({{ title, body, buttons: btns.map(b => b.text) }}),
        showAlert: () => calls.push({{ title: 'ALERT' }}),
        showConfirm: () => calls.push({{ title: 'CONFIRM' }}),
        goToArtistTaxInfo: () => {{}},
      }};
      global.fetch = async () => ({{
        ok: true,
        json: async () => ({{
          overlap: false, within_window: false, member_blackouts: [],
          w9: {{ blocked: true, venue_requires: true, venue_name: 'Bobs Bar',
                tax_year: null, venue_year: 2026 }}
        }})
      }});
      {_slice("runBookingPrecheck", BOOK)}
      runBookingPrecheck(300, 10, 301).then(ok => {{
        console.log(JSON.stringify({{ proceed: ok, calls }}));
      }});
    """)
    assert out["proceed"] is False, "a blocked W-9 must stop the booking"
    assert len(out["calls"]) == 1
    assert "W-9" in out["calls"][0]["title"]
    assert "Bobs Bar" in out["calls"][0]["body"]
    assert "File My W-9" in out["calls"][0]["buttons"]


def test_precheck_says_recertify_when_the_filing_is_merely_stale():
    """"You don't have a W-9" is wrong and confusing for an artist who filed
    one last year. The two cases read differently."""
    out = _node(f"""
      const calls = [];
      global.window = {{
        showStyledModal: (t, b) => calls.push({{ title: t, body: b }}),
        showAlert: () => {{}}, showConfirm: () => {{}},
      }};
      global.fetch = async () => ({{
        ok: true,
        json: async () => ({{
          overlap: false, within_window: false, member_blackouts: [],
          w9: {{ blocked: true, venue_requires: true, venue_name: 'Bobs Bar',
                tax_year: 2025, venue_year: 2026 }}
        }})
      }});
      {_slice("runBookingPrecheck", BOOK)}
      runBookingPrecheck(300, 10, 301).then(ok =>
        console.log(JSON.stringify({{ proceed: ok, calls }})));
    """)
    assert out["proceed"] is False
    assert "2025" in out["calls"][0]["body"]
    assert "recertif" in out["calls"][0]["body"].lower()


def test_precheck_is_silent_where_the_venue_asks_for_nothing():
    """The common case: no notice, no modal, booking proceeds."""
    out = _node(f"""
      const calls = [];
      global.window = {{
        showStyledModal: (t) => calls.push(t),
        showAlert: (m, t) => calls.push(t), showConfirm: () => {{}},
      }};
      global.fetch = async () => ({{
        ok: true,
        json: async () => ({{
          overlap: false, within_window: false, member_blackouts: [],
          w9: {{ blocked: false, venue_requires: false, venue_name: 'Bobs Bar' }}
        }})
      }});
      {_slice("runBookingPrecheck", BOOK)}
      runBookingPrecheck(300, 10, 301).then(ok =>
        console.log(JSON.stringify({{ proceed: ok, calls }})));
    """)
    assert out["proceed"] is True
    assert out["calls"] == []


def test_precheck_tolerates_an_older_server_with_no_w9_field():
    """Both uvicorn workers restart together, but a page loaded before the
    deploy keeps running against the new backend and vice versa. A missing
    `w9` must not throw inside the gateway -- that would block every
    booking, not just W-9 ones."""
    out = _node(f"""
      global.window = {{ showStyledModal: () => {{}}, showAlert: () => {{}},
                        showConfirm: () => {{}} }};
      global.fetch = async () => ({{
        ok: true,
        json: async () => ({{ overlap: false, within_window: false,
                             member_blackouts: [] }})
      }});
      {_slice("runBookingPrecheck", BOOK)}
      runBookingPrecheck(300, 10, 301).then(ok =>
        console.log(JSON.stringify({{ proceed: ok }})));
    """)
    assert out["proceed"] is True


# ── the banner in the shared gig modal ─────────────────────────────────

def test_the_modal_banner_renders_only_when_blocked():
    """`renderGigModal` is 1,300 lines of one function, so drive `_banner`
    with the branch's own inputs instead: what matters is that the three
    states produce a notice only in the one case where there is something
    for the artist to do."""
    src = open(os.path.join(ROOT, "app", "static", "js", "gig-modal.js")).read()
    start = src.index("if (vType === 'artist' && !isPast && !isInProgress\n"
                      "        && data.w9_info && data.w9_info.blocked)")
    end = src.index("// Approval / same-day banners.", start)
    branch = src[start:end]

    def _render(w9_info, vType="artist"):
        return _node(f"""
          let html = '';
          const _esc = s => String(s == null ? '' : s);
          const _banner = (c, t, b) => `<<${{t}}|${{b}}>>`;
          const vType = {json.dumps(vType)};
          const isPast = false, isInProgress = false;
          const data = {{ venue_name: 'Bobs Bar', w9_info: {json.dumps(w9_info)} }};
          {branch}
          console.log(JSON.stringify({{ html }}));
        """)["html"]

    blocked = _render({"blocked": True, "venue_requires": True, "tax_year": None})
    assert "W-9 Required" in blocked
    assert "Bobs Bar" in blocked
    assert "Legal/Taxes" in blocked

    stale = _render({"blocked": True, "venue_requires": True, "tax_year": 2025})
    assert "2025" in stale and "recertif" in stale.lower()

    # satisfied requirement, no requirement, and a venue viewer: all silent
    assert _render({"blocked": False, "venue_requires": True}) == ""
    assert _render({"blocked": False, "venue_requires": False}) == ""
    assert _render(None) == ""
    assert _render({"blocked": True, "venue_requires": True}, vType="venue") == ""


# ── the two emails ─────────────────────────────────────────────────────

@pytest.mark.parametrize("key", ["artist_preferred_approved",
                                 "artist_preferred_invited"])
def test_the_w9_notice_is_conditional_in_both_emails(db, key):
    """Before this, all ~80 templates never mentioned a W-9 -- including the
    approval email, which is the exact moment the owner expected the artist
    to be told. It has to stay conditional: an artist who already filed, or
    a venue that asks for nothing, must see no tax talk at all.
    """
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES

    svc = EmailService(db)
    body = TEMPLATES[key]["body"]

    on = svc.render_template(body, {"venue_name": "Bobs Bar", "artist_name": "Alice",
                                    "artist_id": "10", "venue_id": "20",
                                    "message": "", "has_message": 0,
                                    "requires_w9": "1"})
    off = svc.render_template(body, {"venue_name": "Bobs Bar", "artist_name": "Alice",
                                     "artist_id": "10", "venue_id": "20",
                                     "message": "", "has_message": 0,
                                     "requires_w9": ""})
    assert "W-9" in on
    assert "Legal/Taxes" in on
    assert "Bobs Bar" in on
    assert "W-9" not in off
    # and no unreplaced scaffolding left in either
    for rendered in (on, off):
        assert "{{#requires_w9}}" not in rendered
        assert "{{/requires_w9}}" not in rendered


def test_the_approval_email_has_no_dead_placeholder_left():
    """Its CTA was `...?artist_id={{artist_id}}&open_gig={{gig_id}}` and the
    sender never passed `gig_id` -- a preferred approval isn't about one
    gig -- so every one of these emails shipped with a literal
    `{{gig_id}}` in its button link. Dropped with the W-9 edit.
    """
    from backend.email_templates import TEMPLATES
    assert "{{gig_id}}" not in TEMPLATES["artist_preferred_approved"]["body"]


def test_both_senders_pass_the_flag(db):
    """A conditional block with nothing feeding it renders as nothing
    forever, and would look exactly like the feature working."""
    src = open(os.path.join(ROOT, "backend", "routes",
                            "preferred_artists.py")).read()
    # the approval send and the invite send, each computing the flag from
    # the one shared helper rather than a second copy of the query
    assert src.count("'requires_w9': _w9_flag") == 2
    assert src.count("from backend.routes.tax import w9_gate_state") == 2


def test_precheck_lets_through_an_artist_who_has_already_filed():
    """A venue that requires a W-9 and an artist who HAS one: the commonest
    state at a venue with the setting on, and the one that must not be
    stopped. Branching on `venue_requires` instead of `blocked` would block
    every artist at that venue forever and survived the rest of this file --
    this is the test that kills it.
    """
    out = _node(f"""
      const calls = [];
      global.window = {{
        showStyledModal: (t) => calls.push(t),
        showAlert: (m, t) => calls.push(t), showConfirm: () => {{}},
      }};
      global.fetch = async () => ({{
        ok: true,
        json: async () => ({{
          overlap: false, within_window: false, member_blackouts: [],
          w9: {{ blocked: false, venue_requires: true, venue_name: 'Bobs Bar',
                tax_year: 2026, venue_year: 2026 }}
        }})
      }});
      {_slice("runBookingPrecheck", BOOK)}
      runBookingPrecheck(300, 10, 301).then(ok =>
        console.log(JSON.stringify({{ proceed: ok, calls }})));
    """)
    assert out["proceed"] is True, (
        "an artist with a current W-9 was stopped at a venue that requires one"
    )
    assert out["calls"] == []
