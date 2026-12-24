"""Venue-fired gig reminders, and the artist's way out.

The thing most worth protecting here is that a decline is honoured
*everywhere*. The manual reminder, the scheduler's 4w/2w/1w windows and
the daily digest each build their recipient list separately, so a decline
that only one of them respects would leave the artist still getting mail
from the other two — and a "stop emailing me about this" button that
doesn't is worse than no button.
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.services import gig_reminders as GR


@pytest.fixture
def rdb(db):
    """The two tables this feature owns, plus the handful it reads."""
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS gig_artist_declines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL, artist_id INTEGER NOT NULL,
            user_id INTEGER, source TEXT DEFAULT 'email',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(gig_id, artist_id))"""))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS gig_reminder_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL, venue_id INTEGER NOT NULL,
            user_id INTEGER, audience TEXT, source TEXT DEFAULT 'manual',
            recipient_count INTEGER DEFAULT 0,
            sent_at DATETIME DEFAULT CURRENT_TIMESTAMP)"""))
    db.commit()
    return db


# ── declines ───────────────────────────────────────────────────────────

def test_decline_is_recorded_and_idempotent(rdb):
    GR.record_decline(rdb, 1, 7, user_id=3)
    GR.record_decline(rdb, 1, 7, user_id=3)
    assert GR.has_declined(rdb, 1, 7)
    assert GR.decline_count(rdb, 1) == 1


def test_decline_is_per_gig_not_per_artist(rdb):
    """The whole point: saying no to one Tuesday must not cost the artist
    every other gig at that venue."""
    GR.record_decline(rdb, 1, 7)
    assert GR.has_declined(rdb, 1, 7)
    assert not GR.has_declined(rdb, 2, 7)


def test_decline_can_be_undone(rdb):
    GR.record_decline(rdb, 1, 7)
    GR.clear_decline(rdb, 1, 7)
    assert not GR.has_declined(rdb, 1, 7)
    assert GR.decline_count(rdb, 1) == 0


def test_decline_count_is_per_gig(rdb):
    for aid in (5, 6, 7):
        GR.record_decline(rdb, 1, aid)
    GR.record_decline(rdb, 2, 5)
    assert GR.decline_count(rdb, 1) == 3
    assert GR.decline_count(rdb, 2) == 1


# ── the exclusion fragment the blasts splice in ────────────────────────

def test_exclusion_sql_filters_declined_artists(rdb):
    """`DECLINE_EXCLUSION_SQL` MIRRORS the clause the recipient queries
    carry; it is not spliced into them.

    Corrected 2026-12-24. The docstring said it "is pasted into the
    recipient queries in routes/gigs.py" and nothing imports it -- all
    three senders (both blasts and `_SHARED_EXCLUSIONS`) write their own
    copy, because those queries are plain `text()` strings rather than
    f-strings. So this exercises the shape, and
    `tests/test_a_venue_can_ask_again.py` is what checks the live copies
    still match it. A constant nothing uses, tested, is the `gfToday`
    shape: correct, green, protecting nothing -- worth knowing which of
    the two this is.
    """
    rdb.execute(text("CREATE TABLE IF NOT EXISTS _a (id INTEGER PRIMARY KEY)"))
    for i in (1, 2, 3):
        rdb.execute(text("INSERT INTO _a (id) VALUES (:i)"), {"i": i})
    GR.record_decline(rdb, 99, 2)
    rows = rdb.execute(
        text("SELECT a.id FROM _a a WHERE 1=1" + GR.DECLINE_EXCLUSION_SQL),
        {"gid": 99}).fetchall()
    assert [r[0] for r in rows] == [1, 3]


# ── cooldown ───────────────────────────────────────────────────────────

def test_cooldown_open_before_any_send(rdb):
    state = GR.cooldown_state(rdb, 1)
    assert state["preferred"]["allowed"] and state["radius"]["allowed"]


def test_cooldown_closes_after_a_send(rdb):
    GR.log_send(rdb, 1, 2, 3, "both", 5)
    state = GR.cooldown_state(rdb, 1)
    assert not state["preferred"]["allowed"]
    assert not state["radius"]["allowed"]


def test_preferred_reopens_before_radius(rdb):
    """Preferred artists have a relationship with the venue; everyone in
    range does not. A venue that has already asked the whole town needs to
    change the offer, not repeat it."""
    assert GR.RADIUS_COOLDOWN_HOURS > GR.PREFERRED_COOLDOWN_HOURS
    old = datetime.utcnow() - timedelta(hours=GR.PREFERRED_COOLDOWN_HOURS + 1)
    rdb.execute(text("""INSERT INTO gig_reminder_log
        (gig_id, venue_id, audience, sent_at) VALUES (1, 2, 'both', :t)"""),
        {"t": old.strftime("%Y-%m-%d %H:%M:%S")})
    rdb.commit()
    state = GR.cooldown_state(rdb, 1)
    assert state["preferred"]["allowed"]
    assert not state["radius"]["allowed"]


def test_cooldown_is_per_gig(rdb):
    GR.log_send(rdb, 1, 2, 3, "both", 5)
    assert GR.cooldown_state(rdb, 2)["preferred"]["allowed"]


def test_audience_both_cools_down_each_audience(rdb):
    """A send logged as 'both' must stop a follow-up aimed at either one,
    or the cap is trivially dodged by alternating the checkboxes."""
    GR.log_send(rdb, 1, 2, 3, "both", 5)
    for aud in ("preferred", "radius"):
        assert not GR.cooldown_state(rdb, 1)[aud]["allowed"]


# ── response tokens ────────────────────────────────────────────────────

def test_response_token_round_trip():
    tok = GR.sign_response_token(12, 34, 56)
    assert GR.read_response_token(tok) == {"g": 12, "a": 34, "u": 56}


def test_response_token_rejects_tampering():
    tok = GR.sign_response_token(12, 34, 56)
    with pytest.raises(Exception):
        GR.read_response_token(tok[:-4] + "aaaa")


def test_response_token_is_not_guessable_from_ids():
    """Two different artists on the same gig must not share a link, or one
    artist could decline on another's behalf."""
    assert GR.sign_response_token(1, 2, 3) != GR.sign_response_token(1, 4, 3)


# ── unsubscribe on the hand-built blast mail ───────────────────────────

def test_blast_mail_carries_one_click_unsubscribe():
    """The blasts assemble their own MIME and hand it to `_smtp_send`,
    bypassing EmailService — which was the only place adding the header.
    Gmail and Yahoo have required one-click unsubscribe from bulk senders
    since Feb 2024, and the penalty lands on the sending domain, which
    also carries contracts and payout notices.
    """
    from email.mime.multipart import MIMEMultipart
    from backend.email_service import decorate_unsubscribe
    msg = MIMEMultipart("alternative")
    body = decorate_unsubscribe(msg, "<html><body>hi</body></html>", 42,
                                "venue_gig_reminder", "noreply@gigsfill.com",
                                "https://gigsfill.com")
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "https://gigsfill.com/api/unsubscribe/" in msg["List-Unsubscribe"]
    assert "/api/unsubscribe/" in body          # visible footer link too


def test_unsubscribe_decoration_never_raises_without_a_user():
    """Operational mail passes no user; it must send regardless."""
    from email.mime.multipart import MIMEMultipart
    from backend.email_service import decorate_unsubscribe
    msg = MIMEMultipart("alternative")
    body = decorate_unsubscribe(msg, "<p>x</p>", None, None, "a@b.com")
    assert body == "<p>x</p>"


# ── cancellation blasts share the budget ───────────────────────────────

def test_cancellation_blast_allowed_when_never_sent(rdb):
    assert GR.cancellation_blast_allowed(rdb, 1)


def test_second_cancellation_blast_is_held_off(rdb):
    """`fire_cancelled_gig_blast` had no pre-send check at all, so two
    artists dropping off the same Saturday meant two identical blasts to
    the same list within the hour."""
    GR.log_send(rdb, 1, 2, None, "both", 9, source="cancellation")
    assert not GR.cancellation_blast_allowed(rdb, 1)


def test_cancellation_blast_reopens_after_the_cooldown(rdb):
    """A gig that re-opens weeks later is genuine news — this is a
    cooldown, not the once-ever key the other gig_email_log rows use."""
    old = datetime.utcnow() - timedelta(hours=GR.CANCELLATION_COOLDOWN_HOURS + 1)
    rdb.execute(text("""INSERT INTO gig_reminder_log
        (gig_id, venue_id, audience, source, sent_at)
        VALUES (1, 2, 'both', 'cancellation', :t)"""),
        {"t": old.strftime("%Y-%m-%d %H:%M:%S")})
    rdb.commit()
    assert GR.cancellation_blast_allowed(rdb, 1)


def test_manual_reminder_never_blocks_a_cancellation_blast(rdb):
    """News must not be suppressed by a nudge. A venue nudging on Monday
    cannot stop artists being told on Tuesday that a slot opened up."""
    GR.log_send(rdb, 1, 2, 3, "both", 4, source="manual")
    assert GR.cancellation_blast_allowed(rdb, 1)


def test_cancellation_blast_does_block_a_manual_reminder(rdb):
    """...but the reverse holds: those artists were just emailed about
    this gig, so a nudge on top of it is noise."""
    GR.log_send(rdb, 1, 2, None, "both", 9, source="cancellation")
    state = GR.cooldown_state(rdb, 1)
    assert not state["preferred"]["allowed"]
    assert state["preferred"]["last_source"] == "cancellation"


# ── a gig nobody ever booked ───────────────────────────────────────────

def _past_gig_db(db):
    db.execute(text("""CREATE TABLE IF NOT EXISTS _tz_venues (
        id INTEGER PRIMARY KEY, state TEXT)"""))
    db.commit()
    return db


def test_is_past_blocks_a_date_already_gone(rdb):
    """A gig nobody booked keeps `status='open'` until the scheduler
    prunes it two days after the date. Status alone therefore cannot
    decide whether anything may still be sent about it — without a date
    check a venue could email every artist in town asking them to play a
    night that has already happened."""
    from backend.routes.gig_reminders import _is_past
    from datetime import date, timedelta
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    assert _is_past(rdb, {"date": yesterday, "venue_id": 1})


def test_is_past_allows_tonight(rdb):
    """A gig that starts in three hours is still very much worth
    filling, so the check is date-level, not time-level."""
    from backend.routes.gig_reminders import _is_past
    from datetime import date
    assert not _is_past(rdb, {"date": date.today().isoformat(), "venue_id": 1})


def test_is_past_allows_the_future(rdb):
    from backend.routes.gig_reminders import _is_past
    from datetime import date, timedelta
    assert not _is_past(rdb, {"date": (date.today() + timedelta(days=9)).isoformat(),
                              "venue_id": 1})


def test_is_past_tolerates_a_missing_or_broken_date(rdb):
    """Never block a send because a date failed to parse — that turns a
    formatting problem into a silent outage."""
    from backend.routes.gig_reminders import _is_past
    assert not _is_past(rdb, {"date": None, "venue_id": 1})
    assert not _is_past(rdb, {"date": "not-a-date", "venue_id": 1})


# ── the unsubscribe link has to control the pref the sender reads ───────

def test_every_unsubscribe_type_is_one_some_sender_actually_checks():
    """An unsubscribe token carries a `notification_type`, and the click
    writes `email_preferences(user, that_type, 0)`. If the sender then
    reads a *different* string, the row is never looked at: the recipient
    is told they are unsubscribed and the mail keeps arriving.

    That is worse than shipping no unsubscribe at all — the person
    explicitly asked to stop, and Gmail treats "unsubscribed but still
    receiving" as a strong spam signal against the whole domain.

    It shipped twice: the scheduler minted `notification_key`
    ('open_gig_1w') while checking `template_key` ('venue_open_gig_1w'),
    and the batch blast minted 'new_gig_blast' while checking
    'cancelled_gig_preferred_blast'.

    Parsed rather than grepped — a regex for the call kept capturing
    `user_id` out of `artist.get("user_id")` a couple of arguments
    earlier, which is its own small lesson about matching code by eye.
    """
    import ast
    import re

    root = Path(__file__).parent.parent
    files = ("backend/scheduler.py", "backend/routes/gigs.py",
             "backend/services/gig_reminders.py", "backend/email_service.py")
    sources = {p: (root / p).read_text() for p in files}

    checked = set()
    for src in sources.values():
        checked |= set(re.findall(r"notification_type\s*=\s*['\"]([a-z_0-9]+)['\"]", src))
        checked |= set(re.findall(r"NOTIFICATION_TYPE\s*=\s*['\"]([a-z_0-9]+)['\"]", src))
    assert checked, "found no preference keys at all — the test is not looking in the right place"

    minted_literals, minted_names = set(), set()
    for src in sources.values():
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
            # decorate_unsubscribe(msg, body, user_id, notification_type, ...)
            if name == "decorate_unsubscribe" and len(node.args) >= 4:
                arg = node.args[3]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    minted_literals.add(arg.value)
                elif isinstance(arg, ast.Name):
                    minted_names.add(arg.id)
            for kw in node.keywords:
                if kw.arg != "unsub_type":
                    continue
                if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    minted_literals.add(kw.value.value)
                elif isinstance(kw.value, ast.Name):
                    minted_names.add(kw.value.id)

    assert minted_literals or minted_names, "no unsubscribe types minted anywhere — did the call move?"

    unknown = minted_literals - checked
    assert not unknown, (
        f"unsubscribe types nothing reads: {sorted(unknown)} — the link "
        f"would write a preference row no sender ever checks")

    # `notification_key` is the scheduler's internal window name
    # ('open_gig_1w'); the preference is keyed on the template
    # ('venue_open_gig_1w'). They are never interchangeable.
    assert "notification_key" not in minted_names, (
        "unsub_type=notification_key — that is the window name, not the "
        "preference key the sender reads")


# ── the cooldown row is written before the mail goes ───────────────────

def test_undo_last_send_removes_only_the_latest_manual_row(rdb):
    """The row is written before dispatch so a double click cannot get
    through — which means it has to be removable when the send then
    reaches nobody, or an SMTP outage locks the venue out for two days
    over a failure that was ours."""
    GR.log_send(rdb, 1, 2, 3, "preferred", 4)
    GR.log_send(rdb, 1, 2, 3, "radius", 9)
    GR.undo_last_send(rdb, 1)
    rows = rdb.execute(text(
        "SELECT audience, recipient_count FROM gig_reminder_log WHERE gig_id = 1"
    )).fetchall()
    assert [tuple(r) for r in rows] == [("preferred", 4)]


def test_undo_last_send_never_touches_a_cancellation_row(rdb):
    """A cancellation blast is not ours to roll back — those emails
    really did go out, and removing the row would let a manual reminder
    pile straight on top of them."""
    GR.log_send(rdb, 1, 2, None, "both", 9, source="cancellation")
    GR.undo_last_send(rdb, 1)
    assert not GR.cancellation_blast_allowed(rdb, 1)
    assert GR.last_blast_at(rdb, 1, source="cancellation") is not None


def test_undo_last_send_on_a_gig_with_no_rows_is_harmless(rdb):
    GR.undo_last_send(rdb, 999)
    assert GR.cooldown_state(rdb, 999)["preferred"]["allowed"]


# ── a radius reminder has to be actionable ─────────────────────────────

def test_radius_cta_carries_the_blast_token(rdb):
    """`book_slot` lets a non-preferred artist through only on a blast
    token — one matching `gigs.radius_blast_token`, or simply that column
    being non-NULL. Every other blast stamps it and puts `&blast_token=`
    in the CTA. Without it a radius recipient opens the gig, tries to
    book, and is refused: the entire point of that checkbox, gone.
    """
    import re
    from backend.services.gig_reminders import _render
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES["venue_gig_reminder"]["body"]
    url = ("https://gigsfill.com/app/artist-book-gigs.html"
           "?artist_id=1&open_gig=7&blast_token=abc123")
    body = _render(tpl, {"booking_url": url, "artist_name": "x", "venue_name": "v",
                         "date": "d", "venue_note": "n", "slots_html": "",
                         "not_available_url": "u", "venue_address": "a"})
    href = re.search(r'href="([^"]*artist-book-gigs[^"]*)"', body).group(1)
    assert "blast_token=abc123" in href


def test_preferred_only_cta_has_no_blast_token(rdb):
    """Stamping the token opens the gig to everyone. A venue nudging its
    own preferred list has not asked for that, so the link must not imply
    it either."""
    import re
    from backend.services.gig_reminders import _render
    from backend.email_templates import TEMPLATES
    body = _render(TEMPLATES["venue_gig_reminder"]["body"], {
        "booking_url": "https://gigsfill.com/app/artist-book-gigs.html?artist_id=1&open_gig=7",
        "artist_name": "x", "venue_name": "v", "date": "d", "venue_note": "n",
        "slots_html": "", "not_available_url": "u", "venue_address": "a"})
    href = re.search(r'href="([^"]*artist-book-gigs[^"]*)"', body).group(1)
    assert "blast_token" not in href


# ── the generic modal auto-dismiss must not destroy static modals ──────

def test_auto_dismiss_hides_static_overlays_instead_of_removing_them():
    """`gf-modals.js` dismisses any overlay-shaped element on Escape or a
    backdrop click. `.remove()` is right for one built on the fly, and
    fatal for the ones that live in the page's markup: `#gigModal` and
    the seven other `.modal-overlay` blocks on the venue calendar are
    shown by clearing `.hidden`, so removing the node means that modal
    can never open again without a page refresh.

    Symptom when this regresses: open a gig, press Escape or click
    outside, and every gig on the calendar is dead until you reload.
    """
    src = (Path(__file__).parent.parent / "app/static/js/gf-modals.js").read_text()
    assert "function dismiss(" in src, "the dismiss() helper is gone"
    assert "classList.contains('modal-overlay')" in src, (
        "dismiss() no longer special-cases static .modal-overlay markup")
    # The two call sites must go through it rather than removing directly.
    assert "try { e.target.remove(); } catch (_) {}" not in src
    assert "if (looksLikeModalOverlay(el)) {\n        dismiss(el);" in src


# ── frequency limits follow the venue's own notice windows ────────────

@pytest.fixture
def freqdb(rdb):
    """A venue with a 30-day frequency limit and the four notice windows."""
    # conftest's `db` fixture already defines `venues`, so CREATE IF NOT
    # EXISTS is a no-op — add the column this feature reads.
    rdb.execute(text("""CREATE TABLE IF NOT EXISTS venues (
        id INTEGER PRIMARY KEY, state TEXT)"""))
    try:
        rdb.execute(text("ALTER TABLE venues ADD COLUMN artist_frequency_days INTEGER"))
    except Exception:
        rdb.rollback()
    rdb.execute(text("""CREATE TABLE IF NOT EXISTS venue_email_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT, venue_id INTEGER,
        notification_key TEXT, enabled INTEGER DEFAULT 1,
        time_value INTEGER, time_unit TEXT, waive_frequency INTEGER,
        blast_all_enabled INTEGER DEFAULT 0, blast_all_radius INTEGER DEFAULT 20)"""))
    rdb.execute(text("DELETE FROM venues WHERE id = 2"))
    # conftest's venues table has NOT NULL columns of its own; fill the
    # ones it requires rather than fighting the shared fixture.
    # venues.user_id has a FK to users — create the owner first.
    # users.password is NOT NULL, and `INSERT OR IGNORE` swallows the
    # failure — which then shows up as a FK error on venues instead.
    rdb.execute(text("""INSERT OR IGNORE INTO users (id, email, password)
                        VALUES (901, 'freq@test', 'x')"""))
    rdb.execute(text("""INSERT INTO venues (id, user_id, venue_name, artist_frequency_days)
                        VALUES (2, 901, 'Freq Test', 30)"""))
    for key, tv, tu, waives in (("open_gig_36h", 36, "hours", 1),
                                ("open_gig_1w", 1, "weeks", 1),
                                ("open_gig_2w", 2, "weeks", 0),
                                ("open_gig_4w", 4, "weeks", 0)):
        rdb.execute(text("""INSERT INTO venue_email_notifications
            (venue_id, notification_key, enabled, time_value, time_unit, waive_frequency)
            VALUES (2, :k, 1, :tv, :tu, :w)"""),
            {"k": key, "tv": tv, "tu": tu, "w": waives})
    rdb.commit()
    return rdb


def _gig(days_out, **kw):
    """A gig `days_out` days from the VENUE's today, not the server's.

    `days_until` measures from the venue's own date (falling back to the
    platform timezone, America/Los_Angeles). Building the date from
    `date.today()` instead meant that between UTC midnight and 08:00 the
    server had already rolled over while the venue had not, so "1 day out"
    measured as 2 and the 36-hour window stopped covering it. Green all
    afternoon, red at 00:40 (found 2026-11-13).
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    return dict({"id": 1, "venue_id": 2,
                 "date": (today + timedelta(days=days_out)).isoformat()}, **kw)


def test_near_gig_takes_the_window_that_waives(freqdb):
    """A manual reminder should behave like the automatic blast that would
    fire at this lead time, not invent its own policy. Five days out is
    inside the 1-week notice, and this venue has that set to waive."""
    w = GR.owning_window(freqdb, _gig(5))
    assert w["key"] == "open_gig_1w" and w["waives"] is True


def test_distant_gig_takes_the_window_that_keeps_the_limit(freqdb):
    """Thirteen days out is the 2-week notice, which this venue has set
    NOT to waive — typically because they do not want one act taking
    every week when there is still time to find somebody else."""
    w = GR.owning_window(freqdb, _gig(13))
    assert w["key"] == "open_gig_2w" and w["waives"] is False


def test_tightest_covering_window_wins(freqdb):
    """One day out is covered by all four; the 36-hour notice owns it,
    mirroring the ordering in fire_cancelled_gig_blast."""
    assert GR.owning_window(freqdb, _gig(1))["key"] == "open_gig_36h"


def test_no_window_reaches_far_enough(freqdb):
    """Past every configured window there is no venue intent to borrow,
    so the limit simply stands."""
    assert GR.owning_window(freqdb, _gig(90)) is None


def test_a_disabled_window_is_skipped(freqdb):
    freqdb.execute(text("UPDATE venue_email_notifications SET enabled = 0 "
                        "WHERE notification_key = 'open_gig_1w'"))
    freqdb.commit()
    assert GR.owning_window(freqdb, _gig(5))["key"] == "open_gig_2w"


def test_past_gig_has_no_window(freqdb):
    assert GR.owning_window(freqdb, _gig(-2)) is None


def test_frequency_days_reads_the_venue_default(freqdb):
    assert GR.frequency_days(freqdb, {"venue_id": 2}, 7) == 30


def test_no_limit_configured_blocks_nobody(freqdb):
    freqdb.execute(text("UPDATE venues SET artist_frequency_days = 0 WHERE id = 2"))
    freqdb.commit()
    assert GR.frequency_days(freqdb, {"venue_id": 2}, 7) == 0
    assert not GR.over_frequency_limit(freqdb, _gig(5), 7)


def test_a_blast_token_already_waives_the_limit(freqdb):
    """Booking skips the frequency check when the gig is
    `frequency_exempt` OR carries a blast token (gigs.py:2757), and
    `token_valid` is satisfied by that column merely being non-NULL. So a
    gig that has ever been blasted has no limit left to apply, and the
    dialog says so rather than pretending otherwise."""
    assert GR.frequency_waived(freqdb, _gig(13, radius_blast_token="abc"))
    assert GR.frequency_waived(freqdb, _gig(13, frequency_exempt=1))


def test_the_window_decides_when_nothing_else_has(freqdb):
    """13 days out is the 2-week notice, which this venue keeps; 5 days
    is the 1-week notice, which it waives. Same gig, same venue, opposite
    answers — entirely from settings the venue already made."""
    assert not GR.frequency_waived(freqdb, _gig(13))
    assert GR.frequency_waived(freqdb, _gig(5))


def test_stamping_a_token_waives_it_explicitly(freqdb):
    """Choosing the radius audience stamps a token, so the artists the
    limit was excluding become reachable in the same send."""
    assert GR.frequency_waived(freqdb, _gig(13), explicit=True)
