"""The paragraph that tells a venue who we are contacting, and for how long.

When a booked gig is cancelled, the venue's email carries one paragraph
answering the only question it has: *is somebody else going to play this
night, and who?* `send_cancellation_emails` builds it in two shapes --
one waitlisted artist, or several -- and both were wrong, in opposite
ways, until 2026-12-05.

**The several-artists shape raised NameError and said the wrong thing.**
`_deadline_str` was assigned inside the `len(names) == 1` arm, and the
`else` arm read it anyway. So every cancellation with TWO OR MORE
waitlisted artists raised into the `except Exception as _wl_err` that
wraps the whole block, which logs a warning and leaves
`waitlist_message` empty -- and an empty one then hits `if not
waitlist_message:` and is replaced by the GENERIC paragraph, *"An email
blast will be sent to your Preferred Artists and/or artists within your
configured radius."*

That is the failure this repo keeps re-learning: not a blank, but an
accurate-sounding sentence saying the opposite of the truth. A blast is
not what happens to a gig with a waitlist -- `_send_sequential_offer`
works the queue one act at a time, in order -- so the venue was told its
night had gone out to everyone in radius while the platform was quietly
offering it to three specific acts. Nothing failed loudly, the email
still sent, and the shape that works (exactly one waitlisted artist) is
the one anybody testing by hand would have hit first.

**Both shapes promised "24 hours" when they could not name a clock
time.** `_offer_hours` above them is TIERED by how soon the night is:
0.5 inside 36 hours, 2 inside a week, 24 beyond it. So the literal was
wrong in two tiers out of three, and wrong in the direction that costs
the venue the gig -- a date cancelled the day before gives the act
THIRTY MINUTES, the venue was told it had a day, and so it had no reason
to chase anybody. The duration now comes from `gig_hold._window_label`,
which CLAUDE.md names as the one speller for a window.

Note what this test does NOT do: it never stubs the function that builds
the paragraph. The bug is in which branch runs and what that branch
computes, so a stub with the right arity would pass against it. It reads
the `waitlist_message` variable the real code handed the renderer.
"""
import pytest
from sqlalchemy import text


# ── the harness ───────────────────────────────────────────────────────────
#
# This renders the REAL template through the REAL renderer and reads the
# body the venue would receive, rather than inspecting a variables dict.
# The paragraph is interpolated as `{{waitlist_message}}`, so a dict
# assertion would pass even if the template stopped carrying the row --
# and the whole point of the paragraph is that somebody reads it.


def _real_render():
    from backend.email_service import EmailService
    return EmailService.render_template, EmailService._HTML_SAFE_KEYS


_REAL_RENDER, _REAL_SAFE_KEYS = _real_render()


class _Render(object):
    """EmailService for the cancellation path.

    That path renders the template itself and calls `_smtp_send` directly,
    so this carries the SMTP attributes it reads and the real
    `get_template` / `render_template`. Every method takes `**k` rather
    than a copy of the real signature: a stub that mirrors a signature has
    to be updated with it, and the 2026-11-19 note on `dispatch_spy`
    records what that costs -- an added keyword made the real caller raise
    TypeError, and the caller catches, so the symptom was an email that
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

    # Bound to the REAL implementation at import, before the fixture
    # replaces the name `backend.email_service.EmailService` with this
    # class -- resolving it at call time recurses into this method.
    def render_template(self, template, variables):
        return _REAL_RENDER(self, template, variables)

    def send_notification_email(self, user_email, user_id, notification_type,
                                variables=None, **k):
        return True


@pytest.fixture
def var_spy(monkeypatch):
    import backend.email_service as bes
    import backend.services.email_dispatch as ed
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
    monkeypatch.setattr(ed, "smtp_pooling_supported", lambda: False,
                        raising=False)
    monkeypatch.setattr(ed, "_fetch_venue_detail_vars",
                        lambda db, venue_id, **k: {})
    monkeypatch.setattr(ed, "_pays_vars", lambda *a, **k: {})
    return msgs


def _waitlist_paragraph(msgs):
    """The venue's own rendered copy.

    Both sides of a cancellation render "Gig Cancelled", so the recipient
    is the only reliable way to pick the venue's out -- and the venue is
    the only side that carries this paragraph.
    """
    bodies = [m.get_payload()[0].get_payload(decode=True).decode()
              for m in msgs if m["To"] == "bob@test.com"]
    assert len(bodies) == 1, [m["To"] for m in msgs]
    return bodies[0]


GENERIC = "An email blast will be sent to your Preferred Artists"


def _waitlist(db, gig_id, *names, start_id=9100):
    """N artists on this gig's cancellation waitlist, in order."""
    for i, name in enumerate(names):
        aid = start_id + i
        db.execute(text("INSERT INTO artists (id, user_id, name, state) "
                        "VALUES (:a, 1, :n, 'CA')"), {"a": aid, "n": name})
        db.execute(text(
            "INSERT INTO gig_waitlist (id, gig_id, artist_id, source, "
            "offer_sent, offer_declined) "
            "VALUES (:w, :g, :a, 'cancellation', 0, 0)"),
            {"w": aid, "g": gig_id, "a": aid})
    db.commit()


def _cancel(db, seed, date, start="19:00"):
    from backend.services.email_dispatch import send_cancellation_emails
    send_cancellation_emails(db, {
        "id": seed["gig_id"], "venue_id": seed["venue_id"],
        "artist_id": seed["artist_alice"], "artist_name": "Alice Band",
        "venue_name": "Bobs Bar", "date": date,
        "start_time": start, "end_time": "23:00",
    }, cancellation_reason="van broke down", cancelled_by="artist")


def _far_future(days=60):
    """A date beyond the one-week tier, so `_offer_hours` is 24."""
    from datetime import date, timedelta
    return (date.today() + timedelta(days=days)).isoformat()


def _soon(hours=12):
    """A (date, start_time) inside the 36-hour tier, from the clock the
    CODE reads.

    This was `date.today() + 1 day` at a fixed 19:00, and it failed on
    2026-12-07 at 00:50 UTC -- which is 16:50 the day before in Pacific.
    `_offer_hours` measures against the PLATFORM clock
    (`platform_timezone`, America/Los_Angeles), while `date.today()` is
    the PROCESS clock, which is UTC on this droplet. From about 4pm
    Pacific the two disagree by a day, so UTC-"tomorrow" at 19:00 was
    49.9 hours away and landed in the 2-hour tier instead of the
    30-minute one.

    Exactly the fault CLAUDE.md records under three clocks, in a test
    written the same day as that note -- and the shape it warns about: a
    suite that passes for most of the day and fails in the evening.

    Derived from the platform clock here, so the gap is `hours` whenever
    it runs. Returns the time too, because a date alone cannot pin a gap
    of less than a day.
    """
    from datetime import datetime, timedelta
    try:
        import pytz
        now = datetime.now(pytz.timezone(_platform_tz())).replace(tzinfo=None)
    except Exception:
        now = datetime.utcnow()
    at = now + timedelta(hours=hours)
    return at.strftime("%Y-%m-%d"), at.strftime("%H:%M")


def _platform_tz():
    """The same setting `_offer_hours` reads, with the same default."""
    try:
        from backend.db import get_db_connection
        c = get_db_connection()
        v = c.execute("SELECT setting_value FROM platform_settings "
                      "WHERE setting_key='platform_timezone'").fetchone()
        return (v[0] if v else None) or "America/Los_Angeles"
    except Exception:
        return "America/Los_Angeles"


# ── the several-artists shape ─────────────────────────────────────────────

def test_three_waitlisted_artists_are_named_not_replaced_by_a_blast(
        db, seed_multi_slot_gig, var_spy):
    """The bug, at its own symptom: the venue was told about a blast.

    Asserting only that the names appear would pass against a paragraph
    that ALSO promised a blast, so the generic text is asserted absent as
    well -- that substitution is what the venue actually read.
    """
    _waitlist(db, seed_multi_slot_gig["gig_id"],
              "First Act", "Second Act", "Third Act")
    _cancel(db, seed_multi_slot_gig, _far_future())
    para = _waitlist_paragraph(var_spy)

    assert "3 waitlisted artists" in para, para
    assert "First Act" in para and "Second Act" in para \
        and "Third Act" in para, para
    # The order matters to the venue: #1 was emailed, the rest are queued.
    assert "#1 on the waitlist" in para, para
    assert para.index("First Act") < para.index("Second Act"), para
    # ...and the generic blast paragraph is NOT what it got.
    assert GENERIC not in para, para


def test_two_waitlisted_artists_reach_the_same_shape(
        db, seed_multi_slot_gig, var_spy):
    """Two is the smallest case that takes the `else` arm.

    Kept separate from the three-act test because an off-by-one in the
    branch condition (`len(names) <= 2`, say) would leave that one green.
    """
    _waitlist(db, seed_multi_slot_gig["gig_id"], "First Act", "Second Act")
    _cancel(db, seed_multi_slot_gig, _far_future())
    para = _waitlist_paragraph(var_spy)
    assert "2 waitlisted artists" in para, para
    assert "Second Act" in para, para
    assert GENERIC not in para, para


def test_one_waitlisted_artist_still_reads_the_way_it_did(
        db, seed_multi_slot_gig, var_spy):
    """The shape that always worked, pinned so the hoist did not break it.

    This is the arm anybody testing the feature by hand would have hit,
    which is the whole reason the other one survived.
    """
    _waitlist(db, seed_multi_slot_gig["gig_id"], "Only Act")
    _cancel(db, seed_multi_slot_gig, _far_future())
    para = _waitlist_paragraph(var_spy)
    assert "1 waitlisted artist" in para, para
    assert "Only Act" in para, para
    assert "waitlisted artists" not in para, para   # singular
    assert GENERIC not in para, para


def test_no_waitlist_really_does_get_the_blast_paragraph(
        db, seed_multi_slot_gig, var_spy):
    """The generic text is correct here, and that is why it hid the bug.

    Without this, a fix that simply deleted the generic fallback would
    pass every other test in this file.
    """
    _cancel(db, seed_multi_slot_gig, _far_future())
    para = _waitlist_paragraph(var_spy)
    assert GENERIC in para, para


# ── the duration, when no clock time can be built ─────────────────────────

def test_the_fallback_duration_is_not_a_hardcoded_day(db, seed_multi_slot_gig,
                                                      var_spy, monkeypatch):
    """With the clock time unavailable, the paragraph names the WINDOW.

    `_deadline_str` is suppressed by making the timezone lookup fail,
    which is the only way to reach the fallback arm -- in the normal case
    the paragraph names a clock time ("until 4:43 PM") and no duration.

    The gig is twelve hours out ON THE PLATFORM CLOCK, which is inside
    the 36-hour tier, so the real window is half an hour. Twelve rather
    than "tomorrow": see `_soon`. Both halves are asserted: the honest phrase present AND the
    old literal absent, because a paragraph saying "less than an hour"
    somewhere and "24 hours" elsewhere would satisfy the first alone.
    """
    _waitlist(db, seed_multi_slot_gig["gig_id"], "First Act", "Second Act")
    _no_clock_time(monkeypatch)
    _date, _start = _soon(12)
    _cancel(db, seed_multi_slot_gig, _date, start=_start)
    para = _waitlist_paragraph(var_spy)
    assert "24 hours" not in para, para
    assert "less than an hour" in para, para


def _no_clock_time(monkeypatch):
    """Lose `_deadline_str` and nothing else.

    `zoneinfo.ZoneInfo` is imported INSIDE the branch that builds the
    clock time, so it resolves off the module at call time and patching it
    here reaches it. Patching `email_dispatch._text` does not: that name
    is a function-local `from sqlalchemy import text as _text`, so a
    module-level setattr is invisible to the code under test -- which is
    how the first draft of these two tests passed against the clock-time
    arm while claiming to exercise the fallback.
    """
    import zoneinfo

    def _raise(*a, **k):
        raise RuntimeError("no timezone database here")
    monkeypatch.setattr(zoneinfo, "ZoneInfo", _raise)


def test_a_distant_night_still_says_twenty_four_hours(
        db, seed_multi_slot_gig, var_spy, monkeypatch):
    """The tier where the old literal was RIGHT.

    Without this the fix could have hardcoded "less than an hour" and
    passed the test above. A gig two months out is in the 24-hour tier,
    so the honest answer and the old literal coincide.
    """
    _waitlist(db, seed_multi_slot_gig["gig_id"], "First Act", "Second Act")
    _no_clock_time(monkeypatch)
    _cancel(db, seed_multi_slot_gig, _far_future())
    para = _waitlist_paragraph(var_spy)
    assert "24 hours" in para, para


# ── the speller is shared, not copied ─────────────────────────────────────

def test_the_duration_comes_from_the_one_window_speller():
    """`gig_hold._window_label` is the single speller (CLAUDE.md), and the
    short tier must not come out as "0 hours" -- an offer with minutes on
    it still has to be described as something somebody can act on."""
    from backend.services.gig_hold import _window_label
    assert _window_label(0.5) == "less than an hour"
    assert _window_label(2) == "2 hours"
    assert _window_label(24) == "24 hours"


def test_email_dispatch_does_not_spell_a_window_itself():
    """A second copy of the number is how "24 hours" survived in four
    places after the offer window became venue-chosen (CLAUDE.md). The
    only literal left in this block is the import-failure fallback."""
    from tests.conftest import code_only
    src = code_only(open("backend/services/email_dispatch.py").read())
    # The sole permitted occurrence is the guard around the shared speller.
    assert src.count("24 hours") <= 1, \
        "email_dispatch spells '24 hours' more than once in live code"
    assert "_window_label" in src, \
        "email_dispatch no longer consults the shared window speller"
