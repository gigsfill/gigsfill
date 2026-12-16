"""An offer that has been sent is a state the venue can see and undo.

2026-11-24, the owner, one minute after pressing Send Offers for This
Night on a date Test Artist New had marked itself available for:

  *"the upper part of the Edit Gig modal only shows 'Available for this
  date / No act has marked itself available for this date yet'... so, not
  sure how this should work but this is wrong now. the user should now be
  told they have an offer out to Test Artist New, they have 1 week or
  whatever was selected to respond, maybe a countdown, how many days
  left, etc... There should be a revoke offer, etc... AND, the
  availability list should still be shown so user can always see who is
  in line for this gig"*

and, on the calendar:

  *"the gig bubble also shows Green and OPEN and should show artist
  offered and something to differentiate from the rest"*

The cause is one line in two places. `finalize` flips the picked row to
`source='hold'` and stamps `finalized_at`; `roster_for_gig` selects
`source='availability' AND finalized_at IS NULL`, and
`has_active_waitlist` excludes `source='hold'` on purpose (Jun 2026). So
the moment the offer went out the act left every venue-facing surface,
and each one fell back to its empty state -- which did not say "waiting
on an answer", it said *nobody has answered*. A true query telling the
venue the opposite of the truth.

These tests pin the three feeds that now carry the fact (the night's
panel, the across-the-calendar board, the bubble payload), the state
machine of `revoke_offer`, and the one thing it must do that the hold
panel's Skip Current Artist does not: tell the act.
"""
import datetime as _dtm

import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl

# A real near-future date, not 2099. `get_venue_availability` only looks
# `days` ahead (400 by default, 800 at most), so a fixture dated 2099 is
# outside the board it is meant to be tested on -- which is how the first
# run of `test_the_across_the_calendar_board_reports_the_offer` "passed"
# an empty list.
GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=30)).isoformat()


@pytest.fixture
def aztec(db):
    """A hand-booking venue, a two-slot night, three acts who said yes.

    Same shape as `tests/test_venue_lineup.py`'s, with different ids so
    the two files can never share state through a stale row.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash) VALUES
            (400, 'Az', 'Owner', 'az400@t.test', 'h'),
            (401, 'Head', 'Liner', 'head400@t.test', 'h'),
            (402, 'Op', 'Ener',   'open400@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (400, 400, 'The Aztec', 'Shawnee', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (410, 401, 'Headline Act', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (411, 402, 'Opening Act',  'Shawnee', 'OK', 'Live Band',
             'Duo,Trio', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (400, 400, :d, '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'Saturday Night')"""), {"d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES
            (450, 400, 1, '20:00', '21:00', 150, 'open', 'Live Band',
             'Duo,Trio', 'Rock'),
            (451, 400, 2, '21:30', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (460, 400, 410, 'availability', 0),
               (461, 400, 411, 'availability', 0)"""))
    db.commit()
    return {"venue": 400, "gig": 400, "head": 410, "open": 411,
            "slot_open": 450, "slot_head": 451}


@pytest.fixture
def no_mail(monkeypatch):
    calls = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        calls.append({"gig_id": gig_id,
                                      "artist_id": artist_id}))
    return calls


@pytest.fixture
def sent(monkeypatch):
    """Every template this module would mail, captured.

    `_dispatch_template` is the transport for both the offer and the
    revoke notice, so intercepting it is also the standing rule about
    never mailing a real address from a test.
    """
    out = []
    import backend.services.gig_hold as gh
    # `**k`: `_dispatch_template` takes a `venue_id=` keyword since
    # 2026-12-04 and a fixed-arity stub raises TypeError.
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda db_, **k: out.append(
                            {"to": k["to_email"], "key": k["template_key"],
                             "vars": k["vars"]}))
    return out


def _offer(db, a, artist, slot, window_hours=168):
    vl.pick(db, a["venue"], a["gig"], artist, slot_id=slot)
    db.commit()
    rep = vl.finalize(db, a["venue"], gig_ids=[a["gig"]],
                      artist_ids=[artist], window_hours=window_hours)
    assert rep["sent_count"] == 1, rep
    return rep


# ── the fact the screens were missing ────────────────────────────────────

def test_a_sent_offer_leaves_the_roster(db, aztec, no_mail):
    """The cause, pinned. Not a bug -- the reason the panel needed a third
    feed, and a test that would notice if the filter changed under it."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    names = [r["artist_name"] for r in vl.roster_for_gig(db, aztec["gig"])]
    assert "Headline Act" not in names
    assert "Opening Act" in names, "the acts NOT offered must still show"


def test_the_offer_is_reported_with_its_countdown(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"], window_hours=168)
    offers = vl.offers_for_gig(db, aztec["gig"])
    assert len(offers) == 1
    o = offers[0]
    assert o["artist_name"] == "Headline Act"
    assert o["state"] == "out"
    # A week, minus the seconds the test took.
    assert 167.0 < o["hours_left"] <= 168.0, o
    assert o["slot_number"] == 2 and o["slot_start"] == "21:30"
    assert o["from_lineup"] is True


def test_an_offer_declined_reads_as_declined(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    o = vl.offers_for_gig(db, aztec["gig"])[0]
    assert o["state"] == "declined"
    assert o["hours_left"] is None


def test_an_offer_that_ran_out_reads_as_expired(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_expires_at = "
                    "'2020-01-01 00:00:00' WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    o = vl.offers_for_gig(db, aztec["gig"])[0]
    assert o["state"] == "expired"


def test_an_accepted_offer_reads_as_accepted(db, aztec, no_mail):
    """Read off the SLOT, not the waitlist row. Acceptance is recorded by
    `respond_to_hold_offer` on `gig_slots`, and the waitlist row keeps its
    sent flags either way -- so a feed that inferred it from the row would
    call a booked act's offer outstanding forever."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_slots SET status = 'booked', artist_id = :a "
                    "WHERE id = :s"),
               {"a": aztec["head"], "s": aztec["slot_head"]})
    db.commit()
    o = vl.offers_for_gig(db, aztec["gig"])[0]
    assert o["state"] == "accepted"


def test_outstanding_offers_sort_first(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    _offer(db, aztec, aztec["open"], aztec["slot_open"])
    states = [o["state"] for o in vl.offers_for_gig(db, aztec["gig"])]
    assert states[0] == "out", states


# ── taking one back ──────────────────────────────────────────────────────

def test_revoke_frees_the_night_and_keeps_the_pick(db, aztec, no_mail, sent):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    out = vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    assert out["ok"] and out["artist_name"] == "Headline Act"

    row = db.execute(text("SELECT * FROM gig_waitlist WHERE gig_id = :g "
                          "AND artist_id = :a"),
                     {"g": aztec["gig"], "a": aztec["head"]}).mappings().first()
    assert row["source"] == "availability"
    assert row["finalized_at"] is None
    assert not row["offer_sent"]
    assert row["offer_token"] is None, "a revoked Accept link must stop working"
    assert row["offer_expires_at"] is None
    # Still the venue's choice: it can send again without rebuilding it.
    assert row["picked_at"] is not None
    assert row["picked_slot_id"] == aztec["slot_head"]
    # And back on the panel it vanished from.
    assert "Headline Act" in [r["artist_name"]
                              for r in vl.roster_for_gig(db, aztec["gig"])]
    assert vl.offers_for_gig(db, aztec["gig"]) == []


def test_revoke_unholds_the_night_only_when_it_was_the_last_offer(
        db, aztec, no_mail):
    """A multi-slot night can have two offers out. Revoking one must not
    unlock the other -- `hold_status='active'` is what keeps the platform
    from broadcasting a night whose line-up is being decided."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    _offer(db, aztec, aztec["open"], aztec["slot_open"])
    vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    held = db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                      {"g": aztec["gig"]}).scalar()
    assert held == "active", "one offer is still out"

    vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["open"])
    db.commit()
    held = db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                      {"g": aztec["gig"]}).scalar()
    assert not held, "nothing is out, so nothing is being protected"


def test_an_accepted_offer_cannot_be_revoked(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_slots SET status = 'booked', artist_id = :a "
                    "WHERE id = :s"),
               {"a": aztec["head"], "s": aztec["slot_head"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 409
    assert "cancel the booking" in str(e.value.message).lower()


def test_a_declined_offer_cannot_be_revoked(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 409


def test_an_expired_offer_cannot_be_revoked(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_expires_at = "
                    "'2020-01-01 00:00:00' WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 409
    assert "expired" in str(e.value.message).lower()


def test_a_night_with_no_offer_refuses(db, aztec, no_mail):
    with pytest.raises(vl.LineupError) as e:
        vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 404


def test_another_venue_cannot_revoke_this_ones_offer(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    with pytest.raises(vl.LineupError) as e:
        vl.revoke_offer(db, 999, aztec["gig"], aztec["head"])
    assert e.value.status == 403


# ── the act is TOLD, which is the whole point ────────────────────────────

def test_the_act_is_emailed_that_the_offer_was_withdrawn(db, aztec, no_mail,
                                                         sent):
    """The difference between this and the hold panel's Skip Current
    Artist, which marks the row declined and says nothing."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    told = vl.notify_offer_revoked(db, aztec["gig"], aztec["head"])
    assert told["emailed"] == 1
    keys = [m["key"] for m in sent]
    assert "venue_offer_revoked" in keys, keys


def test_the_revoke_email_is_a_template_in_the_file(db):
    """The owner's rule: every communication to a user is a template, so
    admin can read what GigsFill says to people."""
    from backend.email_templates import TEMPLATES
    assert "venue_offer_revoked" in TEMPLATES
    body = TEMPLATES["venue_offer_revoked"]["body"]
    # Carries its own branded shell, like every other template here.
    assert body.lstrip().startswith('<table role="presentation"')
    # No inverted section: there is no `{{^var}}` pass in any renderer, so
    # one would mail as literal text (CLAUDE.md).
    assert "{{^" not in body


def test_every_variable_the_body_names_is_supplied(db, aztec, no_mail, sent):
    """A body naming a variable the sender does not supply mails a literal
    `{{tag}}`; a TEMPLATE_VARS hint naming one is worse, because it tells
    admin to use it."""
    import re
    from backend.email_templates import TEMPLATES
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    sent.clear()
    vl.notify_offer_revoked(db, aztec["gig"], aztec["head"])
    supplied = set(sent[0]["vars"].keys())
    body = TEMPLATES["venue_offer_revoked"]["body"]
    subject = TEMPLATES["venue_offer_revoked"]["subject"]
    named = set(re.findall(r"\{\{[#/]?(\w+)\}\}", body + subject))
    assert named <= supplied, f"body names unsupplied: {sorted(named - supplied)}"


def test_the_hint_matches_the_body(db):
    """The admin variables guide must not advertise a variable the body
    lacks -- inserting one mails a literal tag to a real person.

    REPOINTED 2026-12-16: the hand-written `TEMPLATE_VARS` map this read is
    gone (25 of 61 entries were wrong), and the guide is derived from the
    body, so the property holds for every template at once. The shared
    assertion lives in tests/test_the_admin_hint_is_the_body.py; what is
    kept here is that this template still HAS variables for the guide to
    show, since a body that lost them would hide the row entirely and read
    as a template with nothing to fill in."""
    import re
    from backend.email_templates import TEMPLATES
    t = TEMPLATES["venue_offer_revoked"]
    named = set(re.findall(r"\{\{[#/]?(\w+)\}\}", t["body"] + t["subject"]))
    assert named, "venue_offer_revoked declares no variables at all"
    for must in ("artist_name", "date"):
        assert must in named, (
            f"venue_offer_revoked no longer names {{{{{must}}}}}, so the "
            f"derived admin guide will not offer it")


# ── the bubble, and the two boards ───────────────────────────────────────

def test_the_calendar_payload_names_the_offered_act(db, aztec, no_mail):
    """`has_active_waitlist` excludes hold rows by design, so the bubble
    had nothing to read and stayed green, labelled OPEN."""
    from backend.routes.gigs import list_venue_gigs
    import types
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    rows = list_venue_gigs(aztec["venue"],
                           user=types.SimpleNamespace(id=400), db=db)
    gig = [g for g in rows if g["id"] == aztec["gig"]][0]
    assert gig["offers_out_count"] == 1
    assert gig["offer_artist_name"] == "Headline Act"
    assert gig["offer_expires_at"]
    assert not gig["has_active_waitlist"], (
        "the old flag still must not fire -- that is why this one exists")
    # Per SLOT, because an offer is about one slot and a multi-slot night
    # can have one offered and one open. Every gig in production is
    # multi-slot, so this is the branch the venue actually sees.
    by_num = {s["slot_number"]: s for s in gig["slots"]}
    assert by_num[2]["offered_artist_name"] == "Headline Act"
    assert by_num[1]["offered_artist_name"] is None


def test_an_accepted_offer_stops_counting_on_the_bubble(db, aztec, no_mail):
    """Once accepted the slot is booked and the bubble says so itself; an
    offer still counted would paint it cyan over the booking."""
    from backend.routes.gigs import list_venue_gigs
    import types
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_slots SET status = 'booked', artist_id = :a "
                    "WHERE id = :s"),
               {"a": aztec["head"], "s": aztec["slot_head"]})
    db.commit()
    gig = [g for g in list_venue_gigs(aztec["venue"],
                                      user=types.SimpleNamespace(id=400), db=db)
           if g["id"] == aztec["gig"]][0]
    assert gig["offers_out_count"] == 0


def test_the_nights_own_panel_reports_the_offer(db, aztec, no_mail):
    from backend.routes.venue_lineup import get_gig_roster
    import types
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    out = get_gig_roster(aztec["venue"], aztec["gig"],
                         user=types.SimpleNamespace(id=400), db=db)
    assert out["offers_out"] == 1
    assert out["offers"][0]["artist_name"] == "Headline Act"
    # And the acts who were NOT offered are still listed.
    assert [r["artist_name"] for r in out["roster"]] == ["Opening Act"]


def test_the_across_the_calendar_board_reports_the_offer(db, aztec, no_mail):
    """The Line-up tab had the same hole for the same reason: its join
    filters `source='availability'`."""
    from backend.routes.waitlist import get_venue_availability
    import types
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    out = get_venue_availability(aztec["venue"],
                                 user=types.SimpleNamespace(id=400), db=db)
    gig = [g for g in out["gigs"] if g["gig_id"] == aztec["gig"]][0]
    assert [o["artist_name"] for o in gig["offers"]] == ["Headline Act"]
    assert [a["artist_name"] for a in gig["available"]] == ["Opening Act"]


def test_the_hold_panel_stands_down_for_a_lineup_offer(db, aztec, no_mail):
    """`hold-mgmt.js` speaks the staged-hold vocabulary -- "Waitlist",
    "Skip Current Artist", and a Release Hold that opens the night to ALL
    artists, which is the one thing a hand-booking venue asked not to
    have. `from_lineup` is how it knows to keep out of the way."""
    from backend.routes.gigs import get_hold_status
    import types
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    out = get_hold_status(aztec["gig"], user=types.SimpleNamespace(id=400),
                          db=db)
    assert out["is_held"] is True
    assert out["from_lineup"] is True


def test_a_staged_hold_keeps_its_own_panel(db, aztec, no_mail):
    """A gig whose hold came from `create_hold_waitlist` has no
    `finalized_at`, and the rotation that panel describes is real."""
    from backend.routes.gigs import get_hold_status
    import types
    db.execute(text("""UPDATE gigs SET hold_status = 'active' WHERE id = :g"""),
               {"g": aztec["gig"]})
    db.execute(text("""UPDATE gig_waitlist
                       SET source = 'hold', offer_sent = 1, position = 0
                       WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    out = get_hold_status(aztec["gig"], user=types.SimpleNamespace(id=400),
                          db=db)
    assert out["from_lineup"] is False


# ── the browser half ─────────────────────────────────────────────────────

def test_the_bubble_and_the_panel_in_a_browser():
    """Drives `tests/js/an_offer_out_is_on_the_bubble.js`.

    The bubble's state machine and the panel's two render branches are
    inside a 252KB and a 4000-line IIFE respectively, so the JS half
    slices them by brace matching and runs them under jsdom. It settles
    which state the bubble is put in and what the panel says -- not how
    either LOOKS, which jsdom cannot answer.
    """
    import subprocess
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/an_offer_out_is_on_the_bubble.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr


def test_the_venue_page_mount_passes_the_offers_through():
    """`_gmMountVenueRoster` is the ONLY mount an `open` gig reaches -- the
    venue calendar opens its own edit form, not the shared modal. A mount
    that forgot the third feed would render the panel with no offers block
    at all, which is exactly the screen that was reported."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "app/static/js/gig-modal.js").read_text()
    i = src.index("window._gmMountVenueRoster")
    block = src[i:src.index("window.fetchModalData", i)]
    assert "availability_offers: data.offers" in block, (
        "the venue edit form's mount must pass the offers it fetched")


# ── the dead ends the deep dive found (not reported) ────────────────────
#
# 2026-11-24, reviewing this framework rather than from a bug report. Both
# are the same shape as the reported one: a row that is correct in the
# table and invisible on every screen.

def test_an_act_who_marks_itself_available_again_comes_back(db, aztec,
                                                            no_mail):
    """`join_waitlist` flips a declined row back to `source='availability'`
    and did NOT clear `finalized_at` -- which `roster_for_gig` filters on.
    So an act who declined (or whose offer ran out) and then marked itself
    available again became a row no surface would show: not in the roster
    (stamped), not in `offers_for_gig` (no longer `'hold'`), not in
    `awaiting_reply` (it has a row). Invisible everywhere, with the act
    believing it had put its hand up."""
    import types
    from backend.routes.waitlist import join_waitlist
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    assert "Headline Act" not in [r["artist_name"]
                                  for r in vl.roster_for_gig(db, aztec["gig"])]

    # A `venue_books` venue only accepts availability from its own
    # approved roster, which is a real gate and not what this test is
    # about -- the act in the fixture answered before anyone thought to
    # make it preferred.
    db.execute(text("""INSERT INTO preferred_artists (venue_id, artist_id,
                                                      status)
                       VALUES (:v, :a, 'approved')"""),
               {"v": aztec["venue"], "a": aztec["head"]})
    db.commit()

    join_waitlist(aztec["gig"], artist_id=aztec["head"],
                  user=types.SimpleNamespace(id=401), db=db)

    row = db.execute(text("SELECT * FROM gig_waitlist WHERE gig_id = :g "
                          "AND artist_id = :a"),
                     {"g": aztec["gig"], "a": aztec["head"]}).mappings().first()
    assert row["source"] == "availability"
    assert row["finalized_at"] is None, "the stamp kept them off the roster"
    assert row["offer_token"] is None, "the old Accept link must not work"
    # The pick goes with it: the act declined that slot, and carrying the
    # pick over would re-arm Finalize to send the same offer again.
    assert row["picked_at"] is None and row["picked_slot_id"] is None
    assert "Headline Act" in [r["artist_name"]
                              for r in vl.roster_for_gig(db, aztec["gig"])], (
        "the act marked itself available and the venue still cannot see it")


def test_a_lapsed_offer_can_be_put_back_on_the_board(db, aztec, no_mail):
    """After a decline or an expiry the row stays `source='hold'`, and
    that was a dead end for the VENUE: `pick` refuses a row that is not an
    availability, and `invite_to_slot` is scoped through `awaiting_reply`,
    which excludes anyone holding a row. So an offer nobody answered --
    most often an email nobody saw -- could never be sent again."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_expires_at = "
                    "'2020-01-01 00:00:00' WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()

    # The dead end, before the door: neither other gesture can reach it.
    with pytest.raises(vl.LineupError):
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                slot_id=aztec["slot_head"])
    db.rollback()

    out = vl.reopen_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    assert out["sent"] is False, "re-opening must not send anything"
    assert "Headline Act" in [r["artist_name"]
                              for r in vl.roster_for_gig(db, aztec["gig"])]
    # And now the ordinary path works again, end to end.
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]],
                      artist_ids=[aztec["head"]], window_hours=48)
    assert rep["sent_count"] == 0, (
        "nothing is picked yet -- the venue chooses the slot again")
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]],
                      artist_ids=[aztec["head"]], window_hours=48)
    assert rep["sent_count"] == 1, rep
    o = vl.offers_for_gig(db, aztec["gig"])[0]
    assert o["state"] == "out" and 47.0 < o["hours_left"] <= 48.0, o


def test_an_offer_still_out_is_revoked_not_reopened(db, aztec, no_mail):
    """Two different gestures with two different consequences: revoking
    emails the act, re-opening tells them nothing because nothing has
    happened to them. Re-opening a live offer would silently drop an offer
    the act is still holding."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    with pytest.raises(vl.LineupError) as e:
        vl.reopen_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 409
    assert "revoke" in str(e.value.message).lower()


def test_an_accepted_offer_cannot_be_reopened(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_slots SET status = 'booked', artist_id = :a "
                    "WHERE id = :s"),
               {"a": aztec["head"], "s": aztec["slot_head"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.reopen_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 409


def test_reopening_clears_an_exhausted_hold(db, aztec, no_mail):
    """A night whose only offer lapsed is left `hold_status='exhausted'`
    by `send_next_hold_offer`. Re-opening must clear it, or the night
    stays flagged as a hold nobody is working."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("""UPDATE gig_waitlist SET offer_declined = 1
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.execute(text("UPDATE gigs SET hold_status = 'exhausted' WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    vl.reopen_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    assert not db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                          {"g": aztec["gig"]}).scalar()


def test_another_venue_cannot_reopen_this_ones_offer(db, aztec, no_mail):
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 "
                    "WHERE gig_id = :g AND artist_id = :a"),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.reopen_offer(db, 999, aztec["gig"], aztec["head"])
    assert e.value.status == 403


# ── the reminder belongs to the offer, not to the gig's old default ─────

def test_the_halfway_reminder_follows_the_window_that_was_sent(db, aztec):
    """`finalize` takes a per-send window — the owner: *"24 hours is too
    fast. the user might be ok with 2 weeks!"* — and writes it into
    `offer_expires_at` without touching `gigs.hold_offer_window_hours`,
    deliberately, because the choice is per send. The sweep read the GIG's
    column, so a 7-day offer on a gig still carrying the 24-hour default
    got its "halfway" nudge at hour 12 of 168 and then never again:
    `reminder_sent_at` is stamped, so the real midpoint passes in silence.
    """
    import datetime as _d
    import backend.services.gig_hold as gh

    sent = []
    _orig = gh._send_hold_offer_email
    gh._send_hold_offer_email = (
        lambda db, gig_id, artist_id, token, is_reminder:
        sent.append({"artist_id": artist_id, "reminder": is_reminder}))
    try:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                slot_id=aztec["slot_head"])
        db.commit()
        rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]],
                          window_hours=168)
        assert rep["sent_count"] == 1, rep
        sent.clear()
        # The gig's own column is still the 24-hour default: that is the
        # state the bug lived in.
        assert (db.execute(text("SELECT COALESCE(hold_offer_window_hours, 24) "
                                "FROM gigs WHERE id = :g"),
                           {"g": aztec["gig"]}).scalar() or 24) == 24

        # 13 hours in. Past half of the GIG's 24, nowhere near half of the
        # 168 hours this act was actually given.
        now = _d.datetime.utcnow()
        db.execute(text("""UPDATE gig_waitlist
                            SET offer_sent_at = :s
                            WHERE gig_id = :g AND artist_id = :a"""),
                   {"s": (now - _d.timedelta(hours=13)
                          ).strftime("%Y-%m-%d %H:%M:%S"),
                    "g": aztec["gig"], "a": aztec["head"]})
        db.commit()
        gh.process_hold_offers(db)
        assert not [m for m in sent if m["reminder"]], (
            "reminded at hour 13 of a 168-hour offer, and that is the only "
            "reminder the act will ever get")

        # Now actually halfway: sent 90 hours ago, expiring in 78.
        db.execute(text("""UPDATE gig_waitlist
                            SET offer_sent_at = :s, offer_expires_at = :e
                            WHERE gig_id = :g AND artist_id = :a"""),
                   {"s": (now - _d.timedelta(hours=90)
                          ).strftime("%Y-%m-%d %H:%M:%S"),
                    "e": (now + _d.timedelta(hours=78)
                          ).strftime("%Y-%m-%d %H:%M:%S"),
                    "g": aztec["gig"], "a": aztec["head"]})
        db.commit()
        gh.process_hold_offers(db)
        assert [m for m in sent if m["reminder"]], (
            "the real midpoint passed with no nudge")
    finally:
        gh._send_hold_offer_email = _orig


def test_a_lapsed_lineup_offer_does_not_get_the_waitlist_email(db, aztec):
    """`hold_exhausted_venue` says "every artist on your hold list has
    either declined or let the offer expire" and offers *"Open it up to
    all artists"* — which is the one thing a venue that books its own
    line-up exists not to do. Same defect as `hold-mgmt.js`'s Release Hold
    button, found in the same pass.

    The venue is not left in the dark: `_notify_venue_decline` has already
    named the act, with `reason='expired'` on a lapse.
    """
    import datetime as _d
    import backend.services.gig_hold as gh

    mails, declines = [], []
    _tpl, _dec = gh._dispatch_template, gh._notify_venue_decline
    gh._dispatch_template = (lambda db_, **k:
                             mails.append(k["template_key"]))
    gh._notify_venue_decline = (lambda db, gig_id, artist_id, reason:
                                declines.append((artist_id, reason)))
    try:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                slot_id=aztec["slot_head"])
        db.commit()
        assert vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]],
                           window_hours=48)["sent_count"] == 1
        mails.clear()
        db.execute(text("""UPDATE gig_waitlist SET offer_expires_at = :e
                            WHERE gig_id = :g AND artist_id = :a"""),
                   {"e": (_d.datetime.utcnow() - _d.timedelta(hours=1)
                          ).strftime("%Y-%m-%d %H:%M:%S"),
                    "g": aztec["gig"], "a": aztec["head"]})
        db.commit()

        gh.process_hold_offers(db)

        assert ("hold_exhausted_venue" not in mails), (
            "told a hand-booking venue to open the night to all artists")
        assert declines and declines[0][1] == "expired", (
            "the accurate per-act notice must still go", declines)
        # The status still flips, because `finalize` lifts it when the
        # venue sends again.
        assert db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                          {"g": aztec["gig"]}).scalar() == "exhausted"
    finally:
        gh._dispatch_template, gh._notify_venue_decline = _tpl, _dec


def test_a_staged_hold_still_gets_it(db, aztec):
    """The positive control. A hold list `create_hold_waitlist` staged has
    no `finalized_at`, the rotation it describes is real, and that email
    is the right one — so suppressing it there would cost a venue the only
    notice that its waitlist ran dry."""
    import datetime as _d
    import backend.services.gig_hold as gh

    mails = []
    _tpl = gh._dispatch_template
    gh._dispatch_template = (lambda db_, **k:
                             mails.append(k["template_key"]))
    try:
        db.execute(text("UPDATE gigs SET hold_status = 'active' WHERE id = :g"),
                   {"g": aztec["gig"]})
        db.execute(text("""UPDATE gig_waitlist
                              SET source = 'hold', offer_sent = 1, position = 0,
                                  offer_token = 'tok-staged',
                                  offer_sent_at = :s, offer_expires_at = :e
                            WHERE gig_id = :g AND artist_id = :a"""),
                   {"g": aztec["gig"], "a": aztec["head"],
                    "s": (_d.datetime.utcnow() - _d.timedelta(hours=30)
                          ).strftime("%Y-%m-%d %H:%M:%S"),
                    "e": (_d.datetime.utcnow() - _d.timedelta(hours=1)
                          ).strftime("%Y-%m-%d %H:%M:%S")})
        db.commit()
        gh.process_hold_offers(db)
        assert "hold_exhausted_venue" in mails, mails
    finally:
        gh._dispatch_template = _tpl


def test_a_bundled_series_offer_is_not_revoked_one_night_at_a_time(db, aztec,
                                                                   no_mail):
    """`start_series_hold` sends ONE email covering every date in a
    recurring series, and every row carries the same `offer_token` --
    which is how `respond_to_series_hold_offer` finds the set. Nulling one
    row's token would leave the act holding an email that still works and
    silently no longer covers the night it names."""
    # A second night in the same series, sharing the token.
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                         end_time, pay, status, artist_type,
                                         is_multi_slot, is_draft,
                                         recurring_group_id)
                       VALUES (402, :v, '2099-07-01', '20:00', '23:00', 400,
                               'open', 'Live Band', 1, 0, 'rg-1')"""),
               {"v": aztec["venue"]})
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    tok = db.execute(text("""SELECT offer_token FROM gig_waitlist
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": aztec["gig"], "a": aztec["head"]}).scalar()
    db.execute(text("""INSERT INTO gig_waitlist (gig_id, artist_id, source,
                                                 position, offer_sent,
                                                 offer_token, offer_declined)
                       VALUES (402, :a, 'hold', 0, 1, :t, 0)"""),
               {"a": aztec["head"], "t": tok})
    db.commit()

    with pytest.raises(vl.LineupError) as e:
        vl.revoke_offer(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert e.value.status == 409
    assert "series" in str(e.value.message).lower()
    # And the token is untouched, so the act's email still works.
    assert db.execute(text("""SELECT offer_token FROM gig_waitlist
                               WHERE gig_id = :g AND artist_id = :a"""),
                      {"g": aztec["gig"], "a": aztec["head"]}).scalar() == tok


# ── what the offer email actually says ───────────────────────────────────
#
# 2026-11-25, the owner, forwarding the offer email the fixture above
# describes: *"artist email, location still bad..."* with the Address row
# pasted as literal `<a href="https://www.google.com/maps/...">11119
# Johnson Drive, Shawnee KS 66203</a>`. That one was already fixed the
# night before (`venue_address_link` joined the shared safe-key set) and
# the mail predated the restart by 57 minutes -- but reading the same
# email end to end turned up two sentences nobody had re-read since June:
#
#   "You have 24 hours to accept or decline. If we don't hear back, the
#    offer moves to the next artist on the venue's list."
#
# on an offer whose window was SEVEN DAYS and which had nobody queued
# behind it. Both halves of that sentence were false, and the first half
# is the expensive one: an artist told they have 24 hours either rushes
# or writes the night off, while the venue waits a week for an answer the
# act thought it had already lost.

def _offer_vars(sent, key="hold_offer_artist"):
    hits = [m for m in sent if m["key"] == key]
    assert hits, [m["key"] for m in sent]
    return hits[-1]["vars"]


def _rendered(key, v):
    import backend.services.gig_hold as gh
    from backend.email_templates import TEMPLATES
    return (gh._render(TEMPLATES[key]["subject"], v),
            gh._render(TEMPLATES[key]["body"], v))


def test_the_window_label_says_what_a_person_would_say():
    import backend.services.gig_hold as gh
    assert gh._window_label(24) == "24 hours"
    assert gh._window_label(48) == "2 days"
    assert gh._window_label(72) == "3 days"
    assert gh._window_label(168) == "1 week"
    assert gh._window_label(336) == "2 weeks"
    # `clamp_offer_window` shortens a window by hours so the offer cannot
    # outlive the night. A week minus half an hour is still a week.
    assert gh._window_label(167.5) == "1 week"
    # Never "0 hours" on an offer that is still live and answerable.
    assert gh._window_label(0.2) == "less than an hour"
    assert gh._window_label(1) == "1 hour"
    # Unparseable falls back to the platform default rather than raising
    # inside a send.
    assert gh._window_label(None) == "24 hours"


def test_the_offer_email_states_the_window_it_was_sent_with(db, aztec, sent):
    """The gig's own column says 24 hours. The offer was sent with 168.

    `venue_lineup.finalize` takes the window PER SEND and writes it to
    the row's `offer_expires_at` without touching
    `gigs.hold_offer_window_hours` -- so a sender that reads the column
    is wrong by six days and looks entirely correct doing it.
    """
    assert db.execute(text("""SELECT hold_offer_window_hours FROM gigs
                               WHERE id = :g"""),
                      {"g": aztec["gig"]}).scalar() in (None, 24)
    _offer(db, aztec, aztec["head"], aztec["slot_head"], window_hours=168)
    v = _offer_vars(sent)
    assert v["offer_window_label"] == "1 week", v["offer_window_label"]
    subj, body = _rendered("hold_offer_artist", v)
    assert "1 week</strong> to accept" in body
    assert "24 hours" not in body, "the June copy is back"


def test_a_24_hour_offer_still_says_24_hours(db, aztec, sent):
    """The fallback is not the bug; pinning it keeps the fix from being
    'always say a week'."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"], window_hours=24)
    v = _offer_vars(sent)
    assert v["offer_window_label"] == "24 hours"
    assert "24 hours</strong> to accept" in _rendered("hold_offer_artist", v)[1]


def test_the_offer_email_does_not_promise_a_next_artist(db, aztec, sent):
    """A line-up offer is one act, one slot, nobody behind it."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    v = _offer_vars(sent)
    assert v["rotation_none"] and not v["rotation_next"]
    body = _rendered("hold_offer_artist", v)[1]
    assert "next artist" not in body
    assert "opens back up" in body
    # Two POSITIVE flags: this renderer has no inverted-section pass, so
    # a `{{^rotation_next}}` would have mailed as literal text.
    assert "{{" not in body, body[body.find("{{"):body.find("{{") + 60]


def test_a_rotation_offer_does_promise_the_next_artist(db, aztec, sent):
    """The other arm of the same condition -- a staged hold list, where
    the sentence has always been true and must stay."""
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    # Someone queued behind: an unsent hold row, which is exactly what
    # `send_next_hold_offer` would advance to.
    db.execute(text("""UPDATE gig_waitlist SET source = 'hold'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["open"]})
    db.commit()
    import backend.services.gig_hold as gh
    tok = db.execute(text("""SELECT offer_token FROM gig_waitlist
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": aztec["gig"], "a": aztec["head"]}).scalar()
    gh._send_hold_offer_email(db, gig_id=aztec["gig"], artist_id=aztec["head"],
                              token=tok, is_reminder=False)
    v = _offer_vars(sent)
    assert v["rotation_next"] and not v["rotation_none"]
    assert "next artist on the venue" in _rendered("hold_offer_artist", v)[1]


def test_the_reminder_counts_down_instead_of_saying_12_hours(db, aztec, sent):
    """Subject, headline and first sentence all said "12 hours", which on
    a week-long offer fires at the midpoint -- three and a half days out.
    """
    _offer(db, aztec, aztec["head"], aztec["slot_head"], window_hours=168)
    # Wind the clock forward to the midpoint, which is where the sweep
    # finds it: the WINDOW is still a week, and half of it is gone. Both
    # timestamps move, so "what is left" and "the whole window" are
    # different strings -- a reminder that prints the window instead of
    # the remainder is the same lie in a new place.
    import datetime as _d
    db.execute(text("""UPDATE gig_waitlist
                          SET offer_sent_at = :s, offer_expires_at = :e
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"s": (_d.datetime.utcnow() - _d.timedelta(hours=84)
                      ).strftime("%Y-%m-%d %H:%M:%S"),
                "e": (_d.datetime.utcnow() + _d.timedelta(hours=84)
                      ).strftime("%Y-%m-%d %H:%M:%S"),
                "g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    import backend.services.gig_hold as gh
    tok = db.execute(text("""SELECT offer_token FROM gig_waitlist
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": aztec["gig"], "a": aztec["head"]}).scalar()
    gh._send_hold_offer_email(db, gig_id=aztec["gig"], artist_id=aztec["head"],
                              token=tok, is_reminder=True)
    v = _offer_vars(sent, "hold_offer_reminder_artist")
    assert v["offer_window_label"] == "1 week", v["offer_window_label"]
    assert v["time_left_label"] in ("3 days", "4 days"), v["time_left_label"]
    assert v["time_left_label"] != v["offer_window_label"]
    subj, body = _rendered("hold_offer_reminder_artist", v)
    assert "12 hours" not in subj and "12 hours" not in body
    assert v["time_left_label"] in subj
    assert v["time_left_label"] + " left on your offer" in body
    assert "{{" not in body


def test_every_variable_the_offer_templates_declare_is_supplied(db, aztec, sent):
    """A declared-but-unsupplied variable is not blank -- `_render` only
    replaces keys it is given, so it mails as literal `{{text}}`."""
    import backend.services.gig_hold as gh
    from backend.email_templates import TEMPLATES
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    tok = db.execute(text("""SELECT offer_token FROM gig_waitlist
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": aztec["gig"], "a": aztec["head"]}).scalar()
    gh._send_hold_offer_email(db, gig_id=aztec["gig"], artist_id=aztec["head"],
                              token=tok, is_reminder=True)
    for key in ("hold_offer_artist", "hold_offer_reminder_artist"):
        v = _offer_vars(sent, key)
        src = TEMPLATES[key]["subject"] + TEMPLATES[key]["body"]
        declared, i = set(), 0
        while True:
            a = src.find("{{", i)
            if a < 0:
                break
            b = src.find("}}", a)
            if b < 0:
                break
            t = src[a + 2:b].lstrip("#/")
            if t and t.replace("_", "").isalnum():
                declared.add(t)
            i = b + 2
        assert not (declared - set(v)), (key, sorted(declared - set(v)))


def test_the_address_row_is_a_link_not_markup(db, aztec, sent):
    """The reported symptom. `venue_address_link` is composed HTML whose
    name predates the `_html` suffix rule, and `gig_hold._render` escapes
    by default -- so until it joined the shared allowlist every hold
    offer mailed the artist a literal anchor tag."""
    db.execute(text("""UPDATE venues SET address_line_1 = '11119 Johnson Drive',
                                         postal_code = '66203'
                        WHERE id = :v"""), {"v": aztec["venue"]})
    db.commit()
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    v = _offer_vars(sent)
    body = _rendered("hold_offer_artist", v)[1]
    assert '<a href="https://www.google.com/maps/search/' in body
    assert "&lt;a href=" not in body
    assert "11119 Johnson Drive" in body


# ── a series offer is a fact about the offer, not about the gig ──────────

def test_one_night_of_a_residency_is_not_a_series_offer(db, aztec):
    """`_offer_is_series`, the discriminator both sweeps now use.

    A series offer is one token stamped across every eligible gig in the
    group. A line-up offer is one token for one night -- and if the night
    happens to belong to a recurring group, the old `bool(
    recurring_group_id)` test sent the act a reminder listing nights it
    was never offered, told the venue it had "declined the series", and
    on the dead end flipped `hold_status='exhausted'` on every gig in the
    group, live offers on other nights included.
    """
    import backend.services.gig_hold as gh
    # A line-up offer: one gig, finalized_at stamped.
    assert gh._offer_is_series(
        {"recurring_group_id": "rg-9", "all_finalized": 1,
         "token_gig_count": 1}) is False
    # A true series offer: several gigs under one token, no finalize.
    assert gh._offer_is_series(
        {"recurring_group_id": "rg-9", "all_finalized": 0,
         "token_gig_count": 4}) is True
    # Not recurring at all.
    assert gh._offer_is_series(
        {"recurring_group_id": None, "all_finalized": 0,
         "token_gig_count": 3}) is False
    # A row the query could not describe falls back to the old answer
    # rather than raising inside the sweep.
    assert gh._offer_is_series({"recurring_group_id": "rg-9"}) is True
    assert gh._offer_is_series({}) is False


def test_a_lineup_offer_on_a_recurring_night_sweeps_per_gig(db, aztec, sent):
    """End to end through `process_hold_offers`: the gig is in a recurring
    group, the offer is a line-up offer, and the reminder that goes out
    must be the per-gig one -- not the series email listing every other
    night in the residency."""
    import backend.services.gig_hold as gh
    import datetime as _d
    db.execute(text("""UPDATE gigs SET recurring_group_id = 'rg-live'
                        WHERE id = :g"""), {"g": aztec["gig"]})
    # A sibling night in the same residency, which the series email would
    # list and the per-gig email cannot.
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                         end_time, pay, status, artist_type,
                                         is_multi_slot, is_draft,
                                         recurring_group_id)
                       VALUES (409, :v, :d, '20:00', '23:00', 400, 'open',
                               'Live Band', 1, 0, 'rg-live')"""),
               {"v": aztec["venue"],
                "d": (_dtm.date.today() + _dtm.timedelta(days=37)).isoformat()})
    db.commit()
    _offer(db, aztec, aztec["head"], aztec["slot_head"], window_hours=168)
    sent.clear()
    # Past the midpoint of the window, which is when the reminder fires.
    db.execute(text("""UPDATE gig_waitlist
                          SET offer_sent_at = :s, offer_expires_at = :e
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"s": (_d.datetime.utcnow() - _d.timedelta(hours=100)
                      ).strftime("%Y-%m-%d %H:%M:%S"),
                "e": (_d.datetime.utcnow() + _d.timedelta(hours=68)
                      ).strftime("%Y-%m-%d %H:%M:%S"),
                "g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    gh.process_hold_offers(db)
    keys = [m["key"] for m in sent]
    assert "hold_offer_reminder_artist" in keys, keys
    assert "hold_series_offer_artist" not in keys, keys
    assert not any("series" in k for k in keys), keys


def test_the_deadline_sentence_in_a_browser():
    """Drives `tests/js/the_offer_deadline_is_one_sentence.js`.

    The act's own calendar is the third surface that was naming the
    deadline wrong, and the only one where the error ran in the dangerous
    direction: `new Date('2026-12-01 22:30:45')` is parsed as LOCAL, so a
    Pacific act read a UTC expiry eight hours late and could click a dead
    link believing the offer was live. That node suite sets
    `TZ=America/Los_Angeles` before it constructs a date, because UTC is
    the one timezone in which the bug is invisible.
    """
    import subprocess
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/the_offer_deadline_is_one_sentence.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr


# ── what the VENUE is told when an offer lapses ──────────────────────────

def test_the_lapse_notice_names_no_window_it_did_not_set(db, aztec, sent):
    """`hold_decline_venue` read "didn't respond within the 24-hour window
    for" and, when somebody was queued, "They have 24h to respond" --
    both literals, on a feature whose window the venue picks per send.
    """
    import backend.services.gig_hold as gh
    _offer(db, aztec, aztec["head"], aztec["slot_head"], window_hours=168)
    sent.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    v = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]
    assert "24" not in v["decline_reason_phrase"], v["decline_reason_phrase"]
    assert "24h" not in v["next_step_note"], v["next_step_note"]
    # And the date is a date a person reads, not a raw ISO string.
    assert "," in v["date"] and v["date"] != GIG_DATE, v["date"]


def test_the_next_act_in_a_rotation_is_given_the_gigs_own_window(db, aztec,
                                                                 sent):
    """The ROTATION's next offer really does take `gigs.
    hold_offer_window_hours` -- `send_next_hold_offer` reads it -- so that
    column is the right source for this sentence. It is still a setting,
    not the number 24."""
    import backend.services.gig_hold as gh
    db.execute(text("""UPDATE gigs SET hold_offer_window_hours = 72
                        WHERE id = :g"""), {"g": aztec["gig"]})
    db.execute(text("""UPDATE gig_waitlist SET source = 'hold'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["open"]})
    db.commit()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="declined")
    v = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]
    assert "Opening Act" in v["next_step_note"]
    assert "3 days to respond" in v["next_step_note"], v["next_step_note"]


# ── what the venue is told happens NEXT, and whether it does ─────────────
#
# 2026-12-05, the owner, reading his own Activity Center after an offer at
# Aztec lapsed: *"Fifty Proof didn't respond in time to the hold / That was
# the last artist on your list. We'll let you know when the offer cycle
# finishes."...But the comment "We'll let you know when the offer cycle
# finishes."...this venue doesn't have this feature, that we go to the next
# artist automatically on the list...so need to adjust this.*
#
# He is right twice over. There was no cycle left to finish, and no email
# coming: `_mark_exhausted_and_notify` reads the same line-up marker and
# deliberately sends nothing, because "open it up to all artists" is the
# one thing `venue_books` exists to prevent. So one function promised a
# follow-up that another had already decided to suppress, and the night sat
# there with nobody being asked.


def _only_hold_row_is_a_rotation(db, a, artist):
    """Make `artist`'s row the rotation's kind: a hold row that `finalize`
    never touched. The shape the old wording was written for."""
    db.execute(text("""UPDATE gig_waitlist
                          SET source = 'hold', finalized_at = NULL,
                              offer_sent = 1, offer_declined = 0
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": a["gig"], "a": artist})
    db.commit()


def test_a_line_up_offer_promises_nothing_it_cannot_do(db, aztec, sent):
    """The reported sentence, gone -- and replaced by what is true."""
    import backend.services.gig_hold as gh
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    sent.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    note = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]["next_step_note"]
    assert "cycle" not in note.lower(), note
    assert "let you know" not in note.lower(), note
    # And it says the two things that ARE true: nobody else is being
    # asked, and the date is the venue's to fill from the Line-Up.
    assert "Nobody else is being asked" in note, note
    assert "Line-Up" in note, note


def test_the_promise_matches_the_email_that_follows(db, aztec, sent,
                                                    monkeypatch):
    """The load-bearing half: the sentence and the sender it predicts read
    ONE answer.

    A line-up offer gets no wrap-up email, so the note must not promise
    one. A rotation that has run out does get it, so the note may. Two
    functions, one `_hold_is_from_lineup` -- and before this they decided
    it separately, which is the whole bug.
    """
    import backend.services.gig_hold as gh

    # (a) the line-up shape
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    sent.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    note = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]["next_step_note"]
    sent.clear()
    gh._mark_exhausted_and_notify(db, aztec["gig"])
    wrapped = [m for m in sent if m["key"] == "hold_exhausted_venue"]
    assert not wrapped, "a line-up offer gets no 'ran out of artists' email"
    assert "follow up" not in note.lower(), (
        "the note promised a follow-up that this gig will never get")

    # (b) the rotation shape, same gig, nothing else changed
    _only_hold_row_is_a_rotation(db, aztec, aztec["head"])
    db.execute(text("""UPDATE gig_waitlist SET source = 'availability'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["open"]})
    db.commit()
    sent.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    note2 = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]["next_step_note"]
    assert "follow up" in note2.lower(), note2
    sent.clear()
    gh._mark_exhausted_and_notify(db, aztec["gig"])
    assert [m for m in sent if m["key"] == "hold_exhausted_venue"], (
        "a rotation that ran out DOES get the wrap-up the note promised")


def test_a_rotation_does_not_name_an_act_it_cannot_offer(db, aztec, sent):
    """`send_next_hold_offer` offers per artist_type BUCKET, so a queued
    act whose type no open slot wants is never asked -- and the old
    prediction named them anyway, which is the same dead end one level
    down."""
    import backend.services.gig_hold as gh
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash)
                       VALUES (403, 'Dee', 'Jay', 'dj400@t.test', 'h')"""))
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type)
                       VALUES (412, 403, 'A DJ', 'Shawnee', 'OK', 'DJ')"""))
    # The only act left in the queue is a DJ; both open slots want a
    # Live Band.
    db.execute(text("""INSERT INTO gig_waitlist (id, gig_id, artist_id,
                                                 source, position)
                       VALUES (462, :g, 412, 'hold', 1)"""),
               {"g": aztec["gig"]})
    _only_hold_row_is_a_rotation(db, aztec, aztec["head"])
    db.execute(text("""UPDATE gig_waitlist SET source = 'availability'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["open"]})
    db.commit()
    sent.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    note = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]["next_step_note"]
    assert "A DJ" not in note, note
    assert "moved on" not in note.lower(), note


def test_the_activity_row_calls_it_an_offer_and_names_the_night(db, aztec,
                                                                sent,
                                                                monkeypatch):
    """*"Fifty Proof didn't respond in time to the hold"* -- `hold` is this
    codebase's internal word, on the one line a venue reads, and the row
    named no night at all."""
    import backend.services.notification_service as ns
    rows = []
    monkeypatch.setattr(ns, "notify_venue_team",
                        lambda db_, vid, typ, title, body, **k:
                        rows.append({"title": title, "body": body}))
    import backend.services.gig_hold as gh
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    rows.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    assert rows, "the venue gets no Activity Center row at all"
    title = rows[-1]["title"]
    assert "hold" not in title.lower(), title
    assert "your offer" in title.lower(), title
    assert "Headline Act" in title, title
    # The night, spelled the way the calendar spells it.
    import datetime as _d
    d = _d.date.fromisoformat(GIG_DATE)
    assert f"{d.strftime('%a')}, {d.strftime('%b')} {d.day}" in title, title


def test_the_decline_email_does_not_assert_a_decline(db):
    """Its subject said "declined your hold -- moving on" on an email whose
    body has `decline_reason_phrase` precisely because a LAPSED offer was
    not declined, and whose next-step note had to stop saying anything
    moves on."""
    from backend.email_templates import TEMPLATES as T
    t = T["hold_decline_venue"]
    assert "declined your hold" not in t["subject"], t["subject"]
    assert "moving on" not in t["subject"].lower(), t["subject"]
    assert "{{decline_reason_phrase}}" in t["subject"], t["subject"]
    assert ">Offer Declined<" not in t["body"]


def test_the_subject_renders_as_text_and_not_as_markup(db, aztec, sent):
    """`_dispatch_template` renders the SUBJECT through the same escaping
    substitution the body gets. That is right for HTML, where `&#39;`
    displays as an apostrophe, and wrong for a subject line, where it
    displays as `&#39;` -- so the moment a variable with an apostrophe in
    it went into the subject, "didn't respond in time to" would have
    mailed as "didn&#39;t respond in time to".

    Pinned on the RENDERED string, because the template and the sender
    each look correct on their own.
    """
    import backend.services.gig_hold as gh
    from backend.email_templates import TEMPLATES as T
    _offer(db, aztec, aztec["head"], aztec["slot_head"])
    sent.clear()
    gh._notify_venue_decline(db, gig_id=aztec["gig"],
                             artist_id=aztec["head"], reason="expired")
    v = [m for m in sent if m["key"] == "hold_decline_venue"][-1]["vars"]
    subject = gh._render(T["hold_decline_venue"]["subject"], v)
    assert "&#" not in subject and "&amp;" not in subject, subject
    assert "did not respond in time to" in subject, subject
    assert "Headline Act" in subject, subject


def test_one_function_answers_whether_a_hold_is_a_line_up(db):
    """No second copy of the `finalized_at` count. The two readers are a
    sentence and the sender it predicts; a second copy is how they came to
    disagree."""
    import inspect
    import backend.services.gig_hold as gh
    src = inspect.getsource(gh)
    from tests.conftest import code_only
    code = code_only(src)
    assert code.count("SUM(CASE WHEN finalized_at") == 1, (
        "the line-up marker is counted in more than one place")
    assert code.count("_hold_is_from_lineup(") >= 3, (
        "both readers must call the helper")
