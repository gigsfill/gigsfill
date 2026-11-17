"""The venue's post-show lineup correction, and the UI that reaches it.

2026-11-17. `POST /api/gigs/{id}/slots/{slot_id}/relineup` shipped on
2026-11-15 with **zero frontend callers**: a venue books a full band at
$400, a duo turns up, and the only control that re-prices the night could
not be clicked. gigs.py even logged "Venue can correct via /relineup",
pointing at a thing that did not exist.

Two consequences this file exists to pin:

  1. The button and the endpoint must agree about whether the window is
     open, or the venue gets a dialog that saves and then 400s. The window
     is MONEY-STATE (the parent venue_charge still 'scheduled'), which in
     practice reads as the venue described it -- "before 5pm the next day"
     -- because the sweep charges at `payment_processing_hour` venue-local
     the day after. The gate stays on the money; the UI names the deadline.

  2. Shipping the button makes a silent pay cut reachable for the first
     time. An artist agreed to $400 as a full band and can now be settled
     at $200 by a dialog they never see. So the correction has to tell
     them, exactly as door_settle mails both sides for the same reason.
"""
import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import lineup_fees as lf
from backend.services import gig_pay as gp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VENUE_USER = SimpleNamespace(id=810, is_admin="false", email="relineup-ui@example.com")
STRANGER = SimpleNamespace(id=811, is_admin="false", email="nope-ui@example.com")


def _gig(db, *, ladder=True, door=False, tz="America/Los_Angeles"):
    """A booked, laddered gig: Solo/Duo/Trio/Full Band at 200/200/300/400,
    booked as a Full Band at $400. `pay` is 200 -- the lowest rung, which
    is what the ladder editor stores and what an unpriced rung falls back
    to (gig_pay.base_pay_cents)."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(810, 'V', 'Owner', :e, 'x', 'false')"),
               {"e": VENUE_USER.email})
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "state, timezone) VALUES (96, 810, 'The Correction', 'CA', :tz)"),
               {"tz": tz})
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, "
                    "band_formats) VALUES (96, 810, 'Flexible Act', "
                    "'Solo,Duo,Trio,Full Band')"))
    rungs = ("20000, 20000, 30000, 40000" if ladder
             else "NULL, NULL, NULL, NULL")
    db.execute(text(f"""INSERT INTO gigs (id, venue_id, date, pay, artist_type,
                            band_formats, status, is_multi_slot, start_time,
                            end_time, pay_solo, pay_duo, pay_trio, pay_full_band)
                       VALUES (960, 96, '2026-11-16', 200, 'Live Band',
                            'Solo,Duo,Trio,Full Band', 'booked', 1,
                            '19:00', '22:00', {rungs})"""))
    if door:
        db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number,
                                start_time, end_time, pay, status, artist_id,
                                booked_lineup, artist_type, deal_type,
                                door_pct, guarantee_cents)
                           VALUES (9600, 960, 1, '19:00', '22:00', 400,
                                'booked', 96, 'Full Band', 'Live Band',
                                'door', 20, 5000)"""))
    else:
        db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number,
                                start_time, end_time, pay, status, artist_id,
                                booked_lineup, artist_type, band_formats)
                           VALUES (9600, 960, 1, '19:00', '22:00', 400,
                                'booked', 96, 'Full Band', 'Live Band',
                                'Solo,Duo,Trio,Full Band')"""))
    db.commit()
    return 960, 9600


def _charge(db, status, sched="2026-11-18 01:00:00"):
    """The parent venue_charge. 2026-11-18 01:00 UTC is 5:00 PM Nov 17
    Pacific -- the day after the gig, which is what the sweep stores."""
    db.execute(text("""INSERT INTO transactions
            (id, gig_id, from_user_id, to_user_id, artist_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status, scheduled_process_at)
        VALUES (9700, 960, 810, 810, 96, 40000, 40000, 38000, 2000,
                'venue_charge', :st, :sc)"""), {"st": status, "sc": sched})
    db.commit()


# ── what the dialog is offered ────────────────────────────────────────────

def test_the_options_endpoint_offers_every_lineup_with_its_fee(db):
    """All four, not the artist's menu. The act that walked in is a fact,
    not a choice: a duo can turn up on a gig that only advertised Trio and
    Full Band and the manager still has to be able to say so."""
    gig_id, slot_id = _gig(db)
    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)

    assert out["has_ladder"] is True
    assert [c["lineup"] for c in out["choices"]] == list(gp.LINEUPS)
    assert {c["lineup"]: c["pay_cents"] for c in out["choices"]} == {
        "Solo": 20000, "Duo": 20000, "Trio": 30000, "Full Band": 40000}
    assert out["booked_lineup"] == "Full Band"
    assert out["current_pay_cents"] == 40000
    assert out["artist_name"] == "Flexible Act"
    assert out["editable"] is True and out["blocked_reason"] is None


def test_a_lineup_the_gig_never_priced_does_not_move_the_money(db):
    """The sharp edge of this feature, and why `priced` has to be on screen.

    `base_pay_cents` falls back to the SLOT's own `pay` before the gig's,
    and on a booked slot that is the figure the booking already wrote. So a
    gig that priced Trio and Full Band, booked as a Full Band at $400, will
    answer $400 for Duo as well -- correcting to Duo re-labels the lineup
    and pays exactly the same.

    That is the documented rule and this test pins it rather than wishing it
    away, because the venue has to be told: the dialog flags the rung as
    unpriced AND its delta line reads "Pay stays at $400.00". The fix for a
    venue that wants to pay a duo less is to price Duo on the gig.
    """
    gig_id, slot_id = _gig(db)
    db.execute(text("UPDATE gigs SET pay_duo = NULL WHERE id = :g"), {"g": gig_id})
    db.commit()

    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    by = {c["lineup"]: c for c in out["choices"]}
    assert by["Duo"]["priced"] is False
    assert by["Duo"]["pay_cents"] == 40000, (
        "the slot's booked pay wins over the gig's flat figure")
    assert out["current_pay_cents"] == 40000, (
        "so the dialog shows no change, which is what the venue must see")
    assert by["Full Band"]["priced"] is True

    # And the correction really is a no-op on the money, not just in the
    # preview -- a reader could reasonably assume the POST resolves it
    # differently from the GET.
    _charge(db, "scheduled")
    got = lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                           user=VENUE_USER, db=db)
    assert got["pay_cents"] == 40000


def test_a_flat_gig_offers_no_correction(db):
    """Where one figure covers every lineup there is nothing to re-price,
    and the control would change only a label. The dialog reads
    `has_ladder` to stay away."""
    gig_id, slot_id = _gig(db, ladder=False)
    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert out["has_ladder"] is False


def test_a_door_slot_has_nothing_to_correct(db):
    """A door slot is priced by its guarantee and its share, never by a
    rung -- `gig_pay.ladder_for` returns {} for one. So the two post-show
    buttons can never both apply to the same slot."""
    gig_id, slot_id = _gig(db, door=True)
    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert out["has_ladder"] is False


def test_a_stranger_cannot_read_someone_elses_booking_options(db):
    gig_id, slot_id = _gig(db)
    with pytest.raises(HTTPException) as err:
        lf.relineup_options(gig_id, slot_id, user=STRANGER, db=db)
    assert err.value.status_code == 403


def test_the_venue_facing_options_do_not_go_through_the_artists_endpoint(db):
    """`/lineup-choices` resolves against the SIGNED-IN artist's own
    band_formats and checks the caller owns that artist, so a venue asking
    it about its booked act gets a 403. That is why this endpoint exists
    rather than reusing it -- a reviewer removing it as a duplicate would
    break the dialog."""
    gig_id, _ = _gig(db)
    # The venue user owns artist 96 in this fixture only because one row
    # had to own both; strip that so the fixture cannot hide the problem.
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(812, 'A', 'Other', 'other-ui@example.com', 'x', 'false')"))
    db.execute(text("UPDATE artists SET user_id = 812 WHERE id = 96"))
    db.commit()

    class _Req:
        query_params = {}
    with pytest.raises(HTTPException) as err:
        lf.lineup_choices(gig_id, _Req(), user=VENUE_USER, db=db)
    assert err.value.status_code == 403


# ── the window: the button and the endpoint must agree ────────────────────

@pytest.mark.parametrize("status,open_window", [
    ("scheduled", True),
    ("test", True),
    ("free_trial", True),
    ("charged", False),
    ("paid", False),
    ("transferred", False),
    ("processing", False),
])
def test_the_options_endpoint_and_the_correction_agree_about_the_window(
        db, status, open_window):
    """THE invariant of this feature.

    `editable` decides whether the dialog lets the venue save; the POST
    decides whether the save succeeds. If they drift, the manager picks a
    lineup, clicks Save and gets a 400 on a gig that has already been
    played -- or, worse, the dialog refuses while the correction is still
    perfectly legal and the venue just overpays. Asserted by driving both
    against the same row rather than by reading the two conditions.
    """
    gig_id, slot_id = _gig(db)
    _charge(db, status)

    opts = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert opts["editable"] is open_window

    if open_window:
        out = lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                               user=VENUE_USER, db=db)
        assert out["pay_cents"] == 20000
        assert opts["blocked_reason"] is None
    else:
        with pytest.raises(HTTPException) as err:
            lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                             user=VENUE_USER, db=db)
        assert err.value.status_code == 400
        assert opts["blocked_reason"] and status in opts["blocked_reason"], (
            "the dialog must name the status it is refusing on, so the "
            "venue can tell admin what happened")


def test_an_unbooked_slot_is_not_correctable(db):
    """Nothing played, so there is nothing to correct -- and the POST
    already refuses it, so the dialog must too."""
    gig_id, slot_id = _gig(db)
    db.execute(text("UPDATE gig_slots SET artist_id = NULL, status = 'open' "
                    "WHERE id = :s"), {"s": slot_id})
    db.commit()

    opts = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert opts["editable"] is False
    with pytest.raises(HTTPException):
        lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                         user=VENUE_USER, db=db)


# ── the deadline the venue actually asked about ───────────────────────────

def test_the_deadline_is_named_in_the_venues_own_clock(db):
    """`scheduled_process_at` is stored naive-UTC by convention
    (utils.venue_local_to_utc_naive). Reading it as local time would move
    the deadline by the whole offset and tell a Pacific venue 1 AM.
    """
    gig_id, slot_id = _gig(db)
    _charge(db, "scheduled", sched="2026-11-18 01:00:00")

    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert out["closes_at_text"].startswith("5:00 PM"), out["closes_at_text"]
    assert "Nov 17" in out["closes_at_text"], out["closes_at_text"]
    assert out["closes_at"] and out["closes_at"].startswith("2026-11-17T17:00")


def test_the_deadline_follows_the_venues_timezone_not_the_servers(db):
    """The same instant, read by an Eastern venue, is 8 PM. A hardcoded
    5 PM in the dialog's copy would be wrong for every venue whose clock
    is not the droplet's."""
    gig_id, slot_id = _gig(db, tz="America/New_York")
    _charge(db, "scheduled", sched="2026-11-18 01:00:00")

    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert out["closes_at_text"].startswith("8:00 PM"), out["closes_at_text"]


def test_the_deadline_falls_back_to_the_day_after_the_gig(db):
    """No charge row yet -- so there is no stored instant to read, and the
    dialog still has to answer the venue's question. 17:00 is the
    `payment_processing_hour` default the scheduler uses."""
    gig_id, slot_id = _gig(db)
    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert out["closes_at_text"].startswith("5:00 PM"), out["closes_at_text"]
    assert "Nov 17" in out["closes_at_text"], (
        "the gig is 2026-11-16, so the sweep is the 17th")


def test_the_deadline_honours_a_changed_processing_hour(db):
    """The hour is a platform setting, not a constant. If admin moves the
    sweep to 2 PM the dialog must not keep promising 5."""
    gig_id, slot_id = _gig(db)
    db.execute(text("INSERT OR REPLACE INTO platform_settings "
                    "(setting_key, setting_value) VALUES "
                    "('payment_processing_hour', '14')"))
    db.commit()
    out = lf.relineup_options(gig_id, slot_id, user=VENUE_USER, db=db)
    assert out["closes_at_text"].startswith("2:00 PM"), out["closes_at_text"]


# ── the artist has to be told ─────────────────────────────────────────────

def _spy_dispatch(monkeypatch):
    """Intercept the transport. Never let a test reach the mailer."""
    calls = {"notify": [], "email": []}
    import backend.services.notification_service as ns
    import backend.services.email_dispatch as ed
    monkeypatch.setattr(ns, "notify_gig_edited",
                        lambda *a, **k: calls["notify"].append((a, k)))
    monkeypatch.setattr(ed, "send_gig_edited_emails",
                        lambda *a, **k: calls["email"].append((a, k)))
    return calls


def test_the_artist_is_told_when_their_pay_is_corrected(db, monkeypatch):
    """The whole reason the dispatch lands with the button.

    Until this had a UI nobody could reach it, so no artist was ever
    affected and the silence cost nothing. From the first click an act that
    agreed to $400 can be settled at $200 by a dialog they never see.
    """
    calls = _spy_dispatch(monkeypatch)
    gig_id, slot_id = _gig(db)
    _charge(db, "scheduled")

    out = lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                           user=VENUE_USER, db=db)
    assert out["pay_cents"] == 20000
    assert len(calls["notify"]) == 1, "no in-app notification"
    assert len(calls["email"]) == 1, "no email"
    assert calls["email"][0][0][1] == gig_id


def test_the_mail_states_the_corrected_lineup_and_figure(db, monkeypatch):
    """The dispatch is reused rather than given its own template because it
    reads `booked_lineup` and `pay` straight off the slot row. That only
    holds if the row is written BEFORE the dispatch fires -- otherwise the
    artist is mailed the lineup they were already told about."""
    seen = {}
    import backend.services.notification_service as ns
    import backend.services.email_dispatch as ed
    monkeypatch.setattr(ns, "notify_gig_edited", lambda *a, **k: None)

    def _capture(_db, gid):
        row = _db.execute(text("SELECT booked_lineup, pay FROM gig_slots "
                               "WHERE gig_id = :g"), {"g": gid}).mappings().first()
        seen.update(dict(row))
    monkeypatch.setattr(ed, "send_gig_edited_emails", _capture)

    gig_id, slot_id = _gig(db)
    _charge(db, "scheduled")
    lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"}, user=VENUE_USER, db=db)

    assert seen["booked_lineup"] == "Duo"
    assert float(seen["pay"]) == 200.0


def test_refiling_the_same_lineup_tells_nobody(db, monkeypatch):
    """Opening the dialog, looking, and saving the lineup already on the
    row is a no-op the venue should not have to explain to the artist.
    Canonicalised, so 'full band' counts as the same answer."""
    calls = _spy_dispatch(monkeypatch)
    gig_id, slot_id = _gig(db)
    _charge(db, "scheduled")

    lf.relineup_slot(gig_id, slot_id, {"lineup": "full band"},
                     user=VENUE_USER, db=db)
    assert calls["notify"] == [] and calls["email"] == []


def test_a_refused_correction_tells_nobody(db, monkeypatch):
    """The money has moved, so nothing changed -- mailing the artist about
    a correction that did not happen would be worse than silence."""
    calls = _spy_dispatch(monkeypatch)
    gig_id, slot_id = _gig(db)
    _charge(db, "charged")

    with pytest.raises(HTTPException):
        lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                         user=VENUE_USER, db=db)
    assert calls["notify"] == [] and calls["email"] == []


def test_a_failing_mailer_does_not_lose_the_correction(db, monkeypatch):
    """Best-effort, as door_settle treats its summary mail. A 500 here
    would hand the venue an error on a correction that IS committed, and
    invite a second attempt against an already-corrected slot."""
    import backend.services.notification_service as ns
    monkeypatch.setattr(ns, "notify_gig_edited",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp down")))
    gig_id, slot_id = _gig(db)
    _charge(db, "scheduled")

    out = lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"},
                           user=VENUE_USER, db=db)
    assert out["pay_cents"] == 20000
    row = db.execute(text("SELECT booked_lineup, pay FROM gig_slots WHERE id = :s"),
                     {"s": slot_id}).mappings().first()
    assert row["booked_lineup"] == "Duo" and float(row["pay"]) == 200.0


# ── the control exists on the screen ──────────────────────────────────────

def _node(script):
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    return res.stdout


def _slot_row_cases():
    """`_slotRow` is a module-level function in gig-modal.js, so it runs
    for real -- no brace-slicing needed. It returns the row's HTML; the
    button either is in it or is not."""
    src = os.path.join(ROOT, "app", "static", "js", "gig-modal.js")
    return f"""
      const fs = require('fs');
      global.window = {{}};
      global.document = {{ getElementById: () => null,
                           querySelectorAll: () => [],
                           createElement: () => ({{ style: {{}} }}) }};
      eval(fs.readFileSync({json.dumps(src)}, 'utf8'));

      const LADDER = [{{lineup:'Solo',pay_cents:20000}},
                      {{lineup:'Duo',pay_cents:20000}},
                      {{lineup:'Trio',pay_cents:30000}},
                      {{lineup:'Full Band',pay_cents:40000}}];
      // Yesterday, so the slot has started whenever this runs.
      const d = new Date(Date.now() - 36e5 * 24);
      const DATE = d.getFullYear() + '-' +
        String(d.getMonth()+1).padStart(2,'0') + '-' +
        String(d.getDate()).padStart(2,'0');

      const gig = {{ id: 960, date: DATE, start_time: '19:00', end_time: '22:00',
                     artist_type: 'Live Band',
                     band_formats: 'Solo,Duo,Trio,Full Band',
                     pay_ladder: LADDER }};
      const slot = {{ id: 9600, slot_number: 1, status: 'booked',
                      artist_id: 96, pay: 400, booked_lineup: 'Full Band',
                      artist_type: 'Live Band',
                      band_formats: 'Solo,Duo,Trio,Full Band',
                      start_time: '19:00', end_time: '22:00',
                      pay_ladder: LADDER }};
      const row = (s, vType, g) => _slotRow(
        Object.assign({{}}, slot, s || {{}}), Object.assign({{}}, gig, g || {{}}),
        vType || 'venue', true, false, {{}}, '19:00');
      const has = (html) => html.indexOf('Correct Lineup') !== -1;

      const out = {{
        venue:        has(row()),
        artist:       has(row({{is_my_slot:true, relationship:'mine'}}, 'artist')),
        door:         has(row({{deal_type:'door', door_pct:20, guarantee_cents:5000,
                                pay_ladder: []}})),
        openSlot:     has(row({{status:'open', artist_id:null}})),
        // The DJ-slot trap: the slot says it has NO rungs, the gig has four.
        emptySlotLadder: has(row({{pay_ladder: []}})),
        // Not yet played -- nothing to correct.
        future:       has(row({{}}, 'venue', {{date:'2099-01-01'}})),
        flatGig:      has(row({{pay_ladder: []}}, 'venue', {{pay_ladder: []}})),
        // The ids the button has to carry, or it opens the wrong slot.
        carriesIds:   row().indexOf('gfOpenRelineup(960, 9600)') !== -1,
      }};
      console.log(JSON.stringify(out));
    """


def test_the_button_is_on_the_slot_row_for_the_venue():
    """It sits inline on the slot it re-prices, where the venue already
    found Add Door Receipts -- that button was moved out of modal-actions
    for being awkward there, so this one starts where that one ended up."""
    got = json.loads(_node(_slot_row_cases()))
    assert got["venue"] is True
    assert got["carriesIds"] is True, (
        "the button must pass the gig AND slot id, or it corrects the "
        "wrong row on a multi-slot night")


def test_the_button_is_venue_only():
    """Artists do not re-price their own bookings. The dialog's JS is not
    even loaded on the artist page."""
    got = json.loads(_node(_slot_row_cases()))
    assert got["artist"] is False


@pytest.mark.parametrize("case", ["door", "openSlot", "future", "flatGig"])
def test_the_button_stays_away_where_there_is_nothing_to_correct(case):
    got = json.loads(_node(_slot_row_cases()))
    assert got[case] is False, f"{case} should not offer a correction"


def test_an_empty_slot_ladder_is_an_answer_not_a_missing_value():
    """The DJ-slot trap, which this codebase has already been bitten by
    once (gig_modal.py:780): every slot carries `pay_ladder`, and an EMPTY
    array means "this slot has no rungs". Falling back to the gig's list is
    how a band's pay range came to sit on a DJ's slot -- and a hand-rolled
    `slot.pay_ladder || data.pay_ladder` here would have put this button
    there too, offering to re-price a DJ as a Full Band."""
    got = json.loads(_node(_slot_row_cases()))
    assert got["emptySlotLadder"] is False


def test_the_dialog_is_loaded_on_the_venue_page_only():
    import pathlib
    venue = pathlib.Path(os.path.join(ROOT, "app", "venue-create-gigs.html")).read_text()
    artist = pathlib.Path(os.path.join(ROOT, "app", "artist-book-gigs.html")).read_text()
    assert "venue-relineup.js" in venue
    assert "venue-relineup.js" not in artist, (
        "the correction is the venue's; loading it on the artist page would "
        "ship a dialog that 403s")
    # Cache-busted like every other script on these pages, or the browser
    # keeps a gig-modal.js that has never heard of the button.
    assert "venue-relineup.js?v=" in venue
    assert "gig-modal.js?v=47" in venue and "gig-modal.js?v=47" in artist


def test_the_dialog_module_runs_against_a_real_dom():
    """Drives tests/js/relineup_dom.js -- the dialog's refusals, its
    delta line and what it actually POSTs."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "relineup_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
