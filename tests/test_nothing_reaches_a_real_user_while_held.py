"""The switch that stops automated mail reaching real users while we work.

2026-12-01. A scheduler restart mailed **seventeen real artists** a
brand-new weekly email before the owner had read a word of it. The owner:
*"make sure this never happens again while we're deve[loping]"*.

The failure is worth stating precisely, because the guard's shape follows
from it. The VENUE digest was held back deliberately -- every venue's week
was pre-claimed so nothing could go out before review, and that worked. The
ARTIST digest was not held, because it was not a new email: it had been
running every morning for months. But the change that shipped alongside it
turned seventeen people who had always received *nothing* into recipients,
and the first scheduler tick after the restart sent to all of them.

Identical risk, guarded on one side only -- so the fix cannot be another
per-sender hold. It is one switch at the transport, where
`_apply_demo_redirect` already lives, defaulting to HELD.
"""
import os
import sqlite3
from email.mime.text import MIMEText

import pytest
from sqlalchemy import text

import backend.email_service as es
from backend.services import dev_mail_hold as hold

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _fresh_caches():
    hold.reset_cache()
    yield
    hold.reset_cache()


@pytest.fixture
def world(db, monkeypatch):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash,
                           is_admin)
        VALUES (90, 'Op', 'Erator', 'admin@gigsfill.test', 'h', 'true'),
               (91, 'Real', 'Artist', 'real@artist.test', 'h', 'false')"""))
    db.commit()
    # `dev_mail_hold` and `demo_mail` both open their own session; point
    # them at this one so the fixture's rows are what they read.
    from backend.db import SessionLocal as _SL
    monkeypatch.setattr("backend.db.SessionLocal", lambda: _NoClose(db))
    return db


class _NoClose:
    """The session, with `close()` disarmed -- the helpers close what they
    open, and closing the fixture's session mid-test ends the test."""
    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def close(self):
        pass


def _mode(db, value):
    db.execute(text("DELETE FROM platform_settings "
                    "WHERE setting_key = 'automated_email_mode'"))
    if value is not None:
        db.execute(text("""INSERT INTO platform_settings
                (setting_key, setting_value) VALUES
                ('automated_email_mode', :v)"""), {"v": value})
    db.commit()
    hold.reset_cache()


def _msg(to="real@artist.test", subject="Your week"):
    m = MIMEText("<p>hi</p>", "html")
    m["From"] = "booking@gigsfill.test"
    m["To"] = to
    m["Subject"] = subject
    return m


# ── the default ──────────────────────────────────────────────────────────

def test_with_no_setting_at_all_mail_is_HELD(world):
    """The one that matters. A fresh database, a missing row, a typo in the
    key -- all of them have to mean held, because the failure mode of
    guessing `live` is mail to real people and the failure mode of guessing
    `hold` is mail to the operator."""
    _mode(world, None)
    assert hold.mode() == "hold"
    m = _msg()
    assert es._apply_dev_hold(m) is True
    assert m["To"] == "admin@gigsfill.test", "a real artist was still addressed"
    assert m["Subject"].startswith("[HELD -> real@artist.test]"), m["Subject"]


def test_an_unreadable_setting_also_holds(world, monkeypatch):
    _mode(world, None)

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no such table: platform_settings")

        def close(self):
            pass

    monkeypatch.setattr("backend.db.SessionLocal", lambda: _Broken())
    hold.reset_cache()
    assert hold.mode() == "hold"


def test_a_garbage_setting_value_holds(world):
    _mode(world, "yes-please-send-it")
    assert hold.mode() == "hold"


# ── releasing it ─────────────────────────────────────────────────────────

def test_live_delivers_to_the_real_recipient(world):
    _mode(world, "live")
    m = _msg()
    assert es._apply_dev_hold(m) is True
    assert m["To"] == "real@artist.test"
    assert "HELD" not in m["Subject"]


def test_live_is_case_and_space_tolerant(world):
    _mode(world, "  LIVE  ")
    assert hold.mode() == "live"


# ── what is exempt, and why the list is short ────────────────────────────

def test_a_password_reset_still_reaches_the_person_waiting_for_it(world):
    """Withholding mail somebody is sitting there waiting for breaks the
    site for a real user, which is a different harm from the one this
    exists to prevent."""
    _mode(world, None)
    for key in sorted(hold.ALWAYS_LIVE):
        m = _msg()
        assert es._apply_dev_hold(m, template_key=key) is True
        assert m["To"] == "real@artist.test", f"{key} was held"


def test_the_exempt_list_is_short_and_interactive_only(world):
    """A long exemption list is the hold not applying. Every entry has to be
    mail triggered by somebody's own action in the same minute -- never a
    digest, blast, reminder or notice."""
    assert len(hold.ALWAYS_LIVE) <= 5, sorted(hold.ALWAYS_LIVE)
    for key in hold.ALWAYS_LIVE:
        for banned in ("digest", "blast", "remind", "weekly", "offer",
                       "payout", "update"):
            assert banned not in key, (
                f"{key!r} is a sweep, not something a person is waiting for")


def test_a_digest_is_never_exempt(world):
    _mode(world, None)
    for key in ("open_gig_digest", "artist_weekly_nothing_new",
                "venue_weekly_update", "venue_unfinalized_picks"):
        m = _msg()
        es._apply_dev_hold(m, template_key=key)
        assert m["To"] == "admin@gigsfill.test", f"{key} escaped the hold"


# ── no admin to divert to ────────────────────────────────────────────────

def test_with_no_admin_address_it_sends_NOTHING(world):
    """A message that can only go to the wrong person is not worth
    attempting -- the same call `demo_mail` makes."""
    _mode(world, None)
    world.execute(text("UPDATE users SET is_admin = 'false' WHERE id = 90"))
    world.commit()
    hold.reset_cache()
    m = _msg()
    assert es._apply_dev_hold(m) is False, (
        "it tried to send with nowhere safe to send to")


def test_mail_already_addressed_to_the_admin_is_left_alone(world):
    """Otherwise every held message gets a second `[HELD -> admin]` prefix
    on the way through, and the operator's own mail reads as a mistake."""
    _mode(world, None)
    m = _msg(to="admin@gigsfill.test", subject="Payout report")
    assert es._apply_dev_hold(m) is True
    assert m["Subject"] == "Payout report"


# ── it is on every send path, not the ones somebody remembered ───────────

def test_both_transports_consult_the_hold(world):
    """`_apply_demo_redirect` had to be lifted out of `_smtp_send` once
    already, because the pooled sender bypassed it and demo isolation was
    resting on a transport being unavailable rather than on a guard
    (2026-11-13). The hold goes beside it on both paths for that reason."""
    import re
    src = open(os.path.join(ROOT, "backend", "email_service.py"),
               encoding="utf-8").read()
    # Every place the demo guard is consulted must consult this one too.
    demo_sites = len(re.findall(r"if not _apply_demo_redirect\(", src))
    hold_sites = len(re.findall(r"if not _apply_dev_hold\(", src))
    assert demo_sites >= 2, demo_sites
    assert hold_sites == demo_sites, (
        f"{demo_sites} send paths check the demo redirect but only "
        f"{hold_sites} check the hold")


def test_the_hold_check_failing_means_held(world, monkeypatch):
    """A guard whose own failure lets mail out is not a guard."""
    _mode(world, None)
    monkeypatch.setattr(hold, "_refresh",
                        lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert hold.redirect_for() is False


def test_the_setting_ships_with_the_schema(world):
    """So a fresh database is held from its first boot, and the switch is
    visible in Admin -> Platform Settings rather than being folklore."""
    src = open(os.path.join(ROOT, "backend", "db.py"), encoding="utf-8").read()
    assert '("automated_email_mode", "hold"' in src, (
        "the default is not in the schema's settings list")


# ── the switch has to be reachable, not just stored ──────────────────────

def test_the_mode_is_readable_and_writable_through_the_admin_api(world):
    """2026-12-01, the owner: *"i dont see hold email setting, where is
    it??"*

    It shipped as a platform_settings row with no control anywhere, and
    both of `/api/admin/settings`' whitelists are hand-written -- so a
    setting absent from them cannot be read or saved however correct the
    row is. Exactly the mistake one layer down, where the weekly-update
    toggle was reported as present because the data backing it existed.

    A setting nothing can change is folklore, not a switch. This drives the
    real GET and the real PUT.
    """
    import asyncio
    from backend.routes import admin as ar

    out = ar.get_settings(admin=True, db=world)
    assert "automated_email_mode" in out, (
        "the admin settings endpoint does not report the mode, so the page "
        "cannot show it")
    assert out["automated_email_mode"] == "hold", (
        "a missing row must read as held, or the page shows a state the "
        "transport disagrees with")

    class _Req:
        async def json(self):
            return {"automated_email_mode": "live"}

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(
            ar.update_settings(_Req(), admin=True, db=world))
    finally:
        loop.close()
    assert ar.get_settings(admin=True, db=world)["automated_email_mode"] == "live", (
        "saving the mode through the admin API did not stick")
    hold.reset_cache()
    assert hold.mode() == "live", (
        "the transport does not see what the admin page just saved")


def test_the_admin_page_draws_a_control_for_it(world):
    """And the control says what the choice MEANS. "Hold" is a state where
    real mail is not going out, which one word in a select does not
    convey."""
    html = open(os.path.join(ROOT, "app", "admin.html"), encoding="utf-8").read()
    assert 'id="automatedEmailMode"' in html, "no control on the admin page"
    assert 'value="hold"' in html and 'value="live"' in html
    assert "mailModeNote" in html, "nothing explains what the choice does"

    js = open(os.path.join(ROOT, "app", "static", "js", "admin-platform.js"),
              encoding="utf-8").read()
    assert "set('automatedEmailMode'" in js, "the control is never populated"
    assert "push(payload, 'automatedEmailMode'" in js, "it is never saved"
    assert "HELD" in js, (
        "the note does not tell the operator where held mail goes")


def test_every_saveable_setting_can_also_be_read_back(world):
    """The rule behind it. A key in the PUT whitelist but not the GET
    response is a setting you can write and never see again -- the page
    would redraw its default over your choice on the next load, which is
    how the weekly-update toggle hid a real opt-out for two artists."""
    src = open(os.path.join(ROOT, "backend", "routes", "admin.py"),
               encoding="utf-8").read()
    i = src.index("key_mapping = {")
    mapping = src[i:src.index("\n    }", i)]
    import re
    writable = set(re.findall(r"'([a-z0-9_]+)':\s*'([a-z0-9_]+)'", mapping))
    stored = {v for _, v in writable}
    # The GET builds one big dict literal; read the keys it reports.
    g = src.index("def get_settings(")
    get_body = src[g:src.index("\n@router", g)]
    reported = set(re.findall(r"'([a-z0-9_]+)':\s*", get_body))
    missing = sorted(k for k in stored if k not in reported)
    assert "automated_email_mode" not in missing, (
        "the mode can be saved but not read back")
