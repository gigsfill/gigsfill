"""A re-booked night asks the venue to countersign again.

2026-12-06, the owner, having cancelled a booking on gig 790 and booked
the same act onto the same slot a second time: *"i just rebooked that
gig, signed contract, but venue didn't receive the contract email telling
them to countersign, it did before when i tried this"*.

The journal said it in one line:

    Contract sign email already sent for gig 790 artist 3 — skipping
    duplicate

`send_contract_sign_email`'s idempotency key was
`contract_sign_needed_{artist_id}` scoped to the gig, and nothing on the
cancel paths that KEEP the gig row cleared it -- only
`delete_gig_completely` wipes `gig_email_log` wholesale, and he had
cancelled a booking, not deleted the night. So the second booking's row
from 21:21 was still sitting there at 22:33, the venue was never
prompted, and the contract stayed at `artist_signed` with the artist
waiting on a countersignature nobody had been asked for.

TWO THINGS MAKE THIS WORTH A FILE OF ITS OWN.

The guard's own comment asserted the behavior it lacked -- *"This
prevents double-send if button double-clicked, but allows re-send after
cancel+rebook"* -- which is the `_hold_redirect_to_contract_landing`
fault again: a comment describing an intention that the code never
implemented, and which therefore reads as already handled to everyone
after.

And somebody HAD hit it, on one path, and patched it locally:
`routes/contracts.py`'s artist-uploads-signed-PDF branch DELETEs this
exact key before calling, commented *"Clear idempotency so venue gets
notified fresh when artist uploads signed PDF"*. One of four call sites
fixed in place, which left the other three broken and the shared guard
still wrong. The key is resolved inside the sender now -- per CONTRACT,
since each booking mints one -- so no caller clears anything and a fifth
call site cannot reintroduce it.

The transport is intercepted, never the sender: the bug is about which
SENDS happen, and a stub of the sender cannot see it (the lesson
`test_the_room_that_said_yes_is_told.py` records).
"""
import pytest
from sqlalchemy import text

import backend.services.email_dispatch as ed


def _real_render():
    from backend.email_service import EmailService
    return EmailService.render_template, EmailService._HTML_SAFE_KEYS


_REAL_RENDER, _REAL_SAFE_KEYS = _real_render()


class _Render(object):
    """EmailService for this path, which renders the template itself and
    calls `_smtp_send` directly. Every method takes `**k`: a stub that
    mirrors a real signature has to be updated with it, and the caller
    here catches `Exception`, so a TypeError would read as an email that
    silently never sent.
    """
    enabled = True
    smtp_server = "smtp.invalid"
    smtp_port = 587
    smtp_username = "x@invalid"
    smtp_password = "p"
    from_name = "GigsFill"
    from_email = "booking@invalid"
    _HTML_SAFE_KEYS = _REAL_SAFE_KEYS

    def __init__(self, db=None):
        pass

    def get_template(self, key):
        from backend.email_templates import TEMPLATES
        return TEMPLATES.get(key)

    def render_template(self, template, variables):
        return _REAL_RENDER(self, template, variables)

    def send_notification_email(self, user_email, user_id, notification_type,
                                variables=None, **k):
        return True


@pytest.fixture
def mail(monkeypatch):
    """Every message the transport was handed. Nothing leaves."""
    import backend.email_service as bes
    msgs = []
    monkeypatch.setattr(bes, "EmailService", _Render)
                        # `**_kw`: `_smtp_send` grows keywords -- it gained
                        # `template_key` at these call sites on 2026-12-28 --
                        # and a fixed-arity stub makes the send raise into the
                        # sender's own except, so the outbox is empty and every
                        # assertion below would be vacuous.
    monkeypatch.setattr(bes, "_smtp_send",
                        lambda host, port, user, pw, msg, **_kw: msgs.append(msg))
    monkeypatch.setattr(bes, "smtp_pooling_supported", lambda: False)
    monkeypatch.setattr(ed, "_fetch_venue_detail_vars",
                        lambda db, venue_id, **k: {})
    return msgs


GIG = 8801
VENUE = 881
ARTIST = 883


@pytest.fixture
def night(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (881, 'V', 'Owner', 'venue881@test.invalid', 'h'),
               (883, 'A', 'Owner', 'artist883@test.invalid', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (:v, 881, 'The Rebook Room', 'Shawnee', 'KS',
                'America/Chicago')"""), {"v": VENUE})
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (:a, 883, 'Second Time Round', 'Shawnee', 'KS',
                'Live Band')"""), {"a": ARTIST})
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (:g, :v, '2027-03-05', '21:00', '23:00', 300, 'open', 1,
                'Live Band')"""), {"g": GIG, "v": VENUE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (88011, :g, 1, '21:00', '23:00', 300, 'booked', :a)"""),
        {"g": GIG, "a": ARTIST})
    db.execute(text("""
        INSERT INTO venue_contracts (id, venue_id, contract_type, name,
                                     contract_body)
        VALUES (8809, :v, 'auto_generated', 'Auto', 'Terms.')"""),
        {"v": VENUE})
    db.commit()
    return {"gig": GIG, "venue": VENUE, "artist": ARTIST}


def _contract(db, cid):
    """One booking's contract, as `book_with_contract` leaves it."""
    db.execute(text("""
        INSERT INTO gig_contracts (id, gig_id, venue_contract_id, venue_id,
                                   artist_id, contract_type, status,
                                   artist_signature_name)
        VALUES (:c, :g, 8809, :v, :a, 'auto_generated', 'artist_signed',
                'A Signer')"""),
        {"c": cid, "g": GIG, "v": VENUE, "a": ARTIST})
    db.commit()


def _send(db):
    ed.send_contract_sign_email(db, VENUE, ARTIST, GIG, "2027-03-05")


def _keys(db):
    return [r[0] for r in db.execute(text(
        "SELECT notification_key FROM gig_email_log WHERE gig_id = :g"),
        {"g": GIG}).fetchall()]


# ── the first booking, which always worked ───────────────────────────────

def test_the_first_signed_contract_prompts_the_venue(db, night, mail):
    _contract(db, 9001)
    _send(db)
    assert len(mail) == 1, f"the venue was not prompted at all: {mail}"
    assert mail[0]["To"] == "venue881@test.invalid", mail[0]["To"]


def test_a_double_clicked_sign_prompts_once(db, night, mail):
    """The guard's real job, which must survive the fix: the same contract
    signed twice is one email."""
    _contract(db, 9001)
    _send(db)
    _send(db)
    _send(db)
    assert len(mail) == 1, (
        f"a double-clicked Sign sent {len(mail)} prompts")


# ── the bug ──────────────────────────────────────────────────────────────

def test_a_rebooked_night_prompts_the_venue_again(db, night, mail):
    """Cancel, re-book the same act on the same night, sign again.

    This is the report. Before the fix the second booking sent NOTHING,
    because the key did not mention the contract and nothing had cleared
    the first booking's row.
    """
    _contract(db, 9001)
    _send(db)
    assert len(mail) == 1

    # The cancel: the contract goes, the gig and its log row stay -- which
    # is what every cancel path that keeps the night does.
    db.execute(text("DELETE FROM gig_contracts WHERE id = 9001"))
    db.commit()
    assert _keys(db), (
        "the fixture no longer reproduces the bug: the first booking's log "
        "row has to SURVIVE the cancel, or there is nothing to collide with")

    # The re-book mints a new contract.
    _contract(db, 9002)
    _send(db)
    assert len(mail) == 2, (
        "the venue was never asked to countersign the second booking -- "
        "the contract sits at artist_signed and the artist waits")
    assert mail[1]["To"] == "venue881@test.invalid"


def test_the_second_booking_is_also_deduped(db, night, mail):
    """The fix must not trade one bug for the other: a double-click on the
    SECOND booking is still one email."""
    _contract(db, 9001)
    _send(db)
    db.execute(text("DELETE FROM gig_contracts WHERE id = 9001"))
    db.commit()
    _contract(db, 9002)
    _send(db)
    _send(db)
    assert len(mail) == 2, f"the re-book sent {len(mail) - 1} prompts"


def test_the_key_names_the_contract(db, night, mail):
    """The mechanism, pinned.

    Without this, a fix that simply stopped writing the row at all would
    pass every test above -- and would send a prompt per click for ever.
    """
    _contract(db, 9001)
    _send(db)
    assert _keys(db) == [f"contract_sign_needed_{ARTIST}_c9001"], _keys(db)
    db.execute(text("DELETE FROM gig_contracts WHERE id = 9001"))
    db.commit()
    _contract(db, 9002)
    _send(db)
    assert sorted(_keys(db)) == [
        f"contract_sign_needed_{ARTIST}_c9001",
        f"contract_sign_needed_{ARTIST}_c9002",
    ], _keys(db)


def test_three_bookings_of_one_night_all_prompt(db, night, mail):
    """An off-by-one in the key would let the second through and stop the
    third."""
    for i, cid in enumerate((9001, 9002, 9003), start=1):
        _contract(db, cid)
        _send(db)
        assert len(mail) == i, f"booking {i} sent {len(mail)} prompts total"
        db.execute(text("DELETE FROM gig_contracts WHERE id = :c"), {"c": cid})
        db.commit()


# ── the fallback, which keeps today's behavior on a lookup failure ───────

def test_with_no_contract_row_it_still_dedupes(db, night, mail):
    """The contract lookup answering nothing falls back to the per-gig
    key -- today's behavior, which errs toward not sending a duplicate.

    Reached by signing with no `gig_contracts` row at all, which is also
    the shape a failed lookup produces.
    """
    _send(db)
    _send(db)
    assert len(mail) == 1, f"the fallback stopped deduping: {len(mail)}"
    assert _keys(db) == [f"contract_sign_needed_{ARTIST}"], _keys(db)


def test_the_old_key_does_not_suppress_a_new_contract(db, night, mail):
    """A row written by the OLD code is still in the live database for
    every night booked before today. It must not go on suppressing the
    next booking for ever -- which is exactly the state gig 790 was in.
    """
    db.execute(text("""
        INSERT INTO gig_email_log (gig_id, venue_id, notification_key,
                                   recipient_count)
        VALUES (:g, :v, :k, 1)"""),
        {"g": GIG, "v": VENUE, "k": f"contract_sign_needed_{ARTIST}"})
    db.commit()
    _contract(db, 9002)
    _send(db)
    assert len(mail) == 1, (
        "a pre-fix log row still blocks the prompt, so every night booked "
        "before today stays stuck")
