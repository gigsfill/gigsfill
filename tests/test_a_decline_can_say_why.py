"""An artist turning an offer down can say why, and the venue sees it.

2026-12-07, the owner: *"when artist declines offer, the splash page just
confirms it, but we don't let them enter a reason that the venue will
see... let's make the decline offers go to a splash page with a text
input for Reason and a final Submit Decline button."*

The note is OPTIONAL, and that is the load-bearing decision. A decline
that cannot be submitted without filling a box is worse than a decline
with no reason: the person is on a phone, in an email, turning work
down, and the venue needs the NO far more than it needs the why. A
blocked form leaves the night held and the venue waiting.

TWO THINGS THE CHANGE ALSO CLOSED.

The GET used to decline IMMEDIATELY for a signed-in owner, so there was
nowhere to say anything -- and that was the last GET-that-mutates on
this route. The Jul 2026 prefetch defense reasoned about WHO the caller
was rather than which verb does the writing, so a signed-in artist whose
mail client previewed the link declined the offer without ever seeing
it. Every caller gets the form now.

And `_notify_venue_decline` already had a parameter called `reason`,
which is NOT this: it is the KIND of ending (`declined` vs `expired`)
that decides whether the venue is told the act said no or simply ran out
of time. The artist's words are `artist_note`, deliberately a different
name.
"""
import pytest
from sqlalchemy import text

import backend.services.gig_hold as gh


# ── the page ─────────────────────────────────────────────────────────────

def _form(**over):
    from backend.routes.gigs import _hold_decline_form
    info = {"venue_name": "The Aztec Shawnee Theater",
            "artist_name": "Fifty Proof", "date": "2026-12-15"}
    info.update(over.pop("info", {}))
    return _hold_decline_form("tok123", info, **over)


def test_the_page_asks_for_a_reason_and_submits_a_decline():
    h = _form()
    assert "name='reason'" in h or 'name="reason"' in h, h[:400]
    assert "Submit Decline" in h
    assert "<textarea" in h


def test_the_reason_is_marked_optional_on_the_page():
    """Not decoration. An artist who thinks the box is required and has
    nothing to say closes the tab, and the night stays held."""
    h = _form()
    assert "optional" in h.lower(), h


def test_the_page_says_the_venue_will_see_it():
    """Somebody typing a reason is writing to the venue, and ought to
    know that before they type."""
    h = _form().lower()
    assert "venue will see" in h, h[:600]


def test_nothing_is_declined_by_opening_the_page():
    h = _form()
    assert "nothing has been declined yet" in h.lower()
    # It POSTs. A GET that mutates is what mail-client prefetch fires.
    assert "method='POST'" in h or 'method="POST"' in h


def test_the_page_names_the_venue_the_act_and_the_night():
    h = _form()
    for bit in ("Aztec Shawnee Theater", "Fifty Proof", "2026-12-15"):
        assert bit in h, bit


def test_a_series_decline_counts_the_nights_instead_of_naming_one():
    """Declining a series turns down N dates, and "for 2026-12-15" would
    describe one of them."""
    h = _form(action="/series-hold/decline/", many=8)
    assert "8" in h and "remaining nights" in h, h[:700]
    assert "/series-hold/decline/tok123" in h


def test_the_textarea_cap_matches_the_servers():
    """A page that accepts more than the server keeps silently truncates
    somebody mid-sentence."""
    h = _form()
    assert f"maxlength='{gh.DECLINE_REASON_MAX}'" in h, h[:900]


def test_a_quote_in_a_name_cannot_break_the_form():
    h = _form(info={"venue_name": 'The "Best" Bar & Grill',
                    "artist_name": "O'Brien <b>"})
    assert "<b>" not in h.split("<form")[0].split("<h1")[1], h[:800]
    assert "&amp;" in h or "&#38;" in h


# ── the note reaches the venue ───────────────────────────────────────────

GIG = 9501
VENUE = 951
ARTIST = 953


@pytest.fixture
def offer(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (951,'V','O','v951@test.invalid','h'),
               (953,'A','O','a953@test.invalid','h')"""))
    db.execute(text("""
        INSERT INTO venues (id,user_id,venue_name,city,state,timezone)
        VALUES (:v,951,'Reason Room','Shawnee','KS','America/Chicago')"""),
        {"v": VENUE})
    db.execute(text("""
        INSERT INTO artists (id,user_id,name,city,state,artist_type)
        VALUES (:a,953,'Says Why','Shawnee','KS','Live Band')"""),
        {"a": ARTIST})
    db.execute(text("""
        INSERT INTO gigs (id,venue_id,date,start_time,end_time,pay,status,
                          is_multi_slot,artist_type,hold_status)
        VALUES (:g,:v,'2027-05-08','21:00','23:00',300,'open',1,'Live Band',
                'active')"""), {"g": GIG, "v": VENUE})
    db.execute(text("""
        INSERT INTO gig_slots (id,gig_id,slot_number,start_time,end_time,pay,
                               status,artist_type)
        VALUES (95011,:g,1,'21:00','23:00',300,'open','Live Band')"""),
        {"g": GIG})
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id,artist_id,source,offer_sent,
                                  offer_token,offer_declined,
                                  offer_expires_at)
        VALUES (:g,:a,'hold',1,'tok-reason',0,
                datetime('now','+5 days'))"""),
        {"g": GIG, "a": ARTIST})
    db.commit()
    return {"gig": GIG, "venue": VENUE, "artist": ARTIST, "token": "tok-reason"}


def _stored(db):
    return db.execute(text(
        "SELECT decline_reason FROM gig_waitlist WHERE gig_id = :g"),
        {"g": GIG}).scalar()


def _decline(db, why=None, monkeypatch=None):
    return gh.respond_to_hold_offer(db, token="tok-reason", action="decline",
                                    decline_reason=why)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """Nothing leaves, and the rotation is not the subject here."""
    monkeypatch.setattr(gh, "_dispatch_template", lambda *a, **k: True)
    monkeypatch.setattr(gh, "send_next_hold_offer", lambda *a, **k: None)


def test_the_reason_is_stored(db, offer):
    out = _decline(db, "Already booked that night at The Other Room.")
    assert out.get("ok"), out
    assert _stored(db) == "Already booked that night at The Other Room."


def test_a_blank_reason_is_stored_as_nothing(db, offer):
    """Not an empty string: a caller reading this column must be able to
    say "no reason given" without trimming first."""
    assert _decline(db, "   ").get("ok")
    assert _stored(db) is None


def test_no_reason_at_all_still_declines(db, offer):
    """THE RULE. The decline is the thing the venue needs."""
    assert _decline(db).get("ok")
    assert _stored(db) is None
    declined = db.execute(text(
        "SELECT offer_declined FROM gig_waitlist WHERE gig_id = :g"),
        {"g": GIG}).scalar()
    assert declined == 1, "the decline itself did not happen"


def test_an_over_long_reason_is_cut_at_the_cap(db, offer):
    """Capped at the one door every decline passes through, not at the
    form: a length the page enforces is a length a POST can ignore, and
    this value lands in an email body and an Activity Center row."""
    assert _decline(db, "x" * (gh.DECLINE_REASON_MAX + 500)).get("ok")
    got = _stored(db)
    assert len(got) <= gh.DECLINE_REASON_MAX + 1, len(got)
    assert got.endswith("…"), got[-20:]


def test_the_venue_email_carries_the_note_behind_a_positive_flag(db, offer,
                                                                 monkeypatch):
    """This renderer has no `{{^var}}` pass, so an inverted section would
    mail as literal text -- the flag has to be positive."""
    seen = {}
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda db_, to_email, template_key, vars, **k:
                            seen.update({"key": template_key, "vars": vars}))
    _decline(db, "Pay is below our rate for a Friday.")
    assert seen.get("key") == "hold_decline_venue", seen
    assert seen["vars"]["artist_note_any"] == "1"
    assert seen["vars"]["artist_note"] == "Pay is below our rate for a Friday."


def test_no_note_means_an_empty_flag_so_the_block_is_dropped(db, offer,
                                                             monkeypatch):
    """Without this the flag could be hardcoded on and every decline email
    would carry an empty quote block."""
    seen = {}
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda db_, to_email, template_key, vars, **k:
                            seen.update({"vars": vars}))
    _decline(db)
    assert seen["vars"]["artist_note_any"] == ""
    assert seen["vars"]["artist_note"] == ""


def test_the_template_renders_the_note_only_when_there_is_one():
    """The vars are not the email. Rendered both ways through the REAL
    template, because a variables-dict assertion passes even if the body
    stops carrying the section."""
    from backend.email_templates import TEMPLATES
    from backend.email_service import EmailService
    body = TEMPLATES["hold_decline_venue"]["body"]
    base = {"artist_name": "Says Why", "date": "2027-05-08",
            "decline_reason_phrase": "declined", "next_step_note": "n",
            "venue_id": "951"}
    with_note = EmailService.render_template(
        None, body, dict(base, artist_note_any="1",
                         artist_note="Too far to travel."))
    without = EmailService.render_template(
        None, body, dict(base, artist_note_any="", artist_note=""))
    assert "Too far to travel." in with_note
    assert "What they said" in with_note
    assert "What they said" not in without, (
        "the quote block renders on a decline with no note")
    # And the section tags never reach a reader either way.
    for out in (with_note, without):
        assert "{{#artist_note_any}}" not in out
        assert "{{/artist_note_any}}" not in out


def test_the_activity_center_row_quotes_the_act(db, offer, monkeypatch):
    """A venue that works from the dashboard would otherwise have to go
    back to its inbox to read why."""
    rows = []
    monkeypatch.setattr(gh, "_create_venue_notification",
                        lambda db_, vid, title, body, **k:
                            rows.append((title, body)))
    _decline(db, "Drummer is away.")
    assert rows, "the venue got no Activity Center row at all"
    title, body = rows[0]
    assert "Drummer is away." in body, body
    assert "Says Why" in body, body


def test_the_board_shows_the_note_on_a_declined_offer_only(db, offer):
    """`offers_for_gig` is what the venue's own screen reads."""
    from backend.services import venue_lineup as vl
    _decline(db, "Clashes with a wedding.")
    rows = vl.offers_for_gig(db, GIG)
    assert rows, "the offer vanished from the board"
    r = rows[0]
    assert r["state"] == "declined", r["state"]
    assert r["decline_reason"] == "Clashes with a wedding."


def test_an_expired_offer_carries_no_note(db, offer):
    """A stale note on any other state would caption a live offer with a
    refusal."""
    from backend.services import venue_lineup as vl
    db.execute(text("UPDATE gig_waitlist SET decline_reason = 'stale', "
                    "offer_expires_at = datetime('now','-1 day') "
                    "WHERE gig_id = :g"), {"g": GIG})
    db.commit()
    r = vl.offers_for_gig(db, GIG)[0]
    assert r["state"] == "expired", r["state"]
    assert r["decline_reason"] == "", r


def test_losing_the_column_does_not_cost_the_decline(db, offer, monkeypatch):
    """The column is additive. A database that has not had the schema run
    must still be able to say no -- a lost sentence is a lost sentence, a
    refused decline leaves the night held."""
    real = db.execute

    def _boom(stmt, *a, **k):
        if "decline_reason" in str(stmt):
            raise RuntimeError("no such column: decline_reason")
        return real(stmt, *a, **k)

    monkeypatch.setattr(db, "execute", _boom)
    out = gh.respond_to_hold_offer(db, token="tok-reason", action="decline",
                                   decline_reason="whatever")
    monkeypatch.undo()
    assert out.get("ok"), out
    assert db.execute(text(
        "SELECT offer_declined FROM gig_waitlist WHERE gig_id = :g"),
        {"g": GIG}).scalar() == 1
