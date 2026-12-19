"""The switch that stops automated mail reaching real users while we work.

2026-12-01, the owner, after a scheduler restart mailed seventeen real
artists a brand-new weekly email before he had read it: *"make sure this
never happens again while we're deve[loping]"*.

What went wrong is worth stating exactly, because the guard is shaped by it.
The venue digest was held back deliberately -- its week was pre-claimed so
nothing could go out before review. The ARTIST digest was not, because it
was not a "new" email; it had been running daily for months. But the change
that shipped with it turned seventeen people who had always received
*nothing* into recipients, and the scheduler's first tick after the restart
sent to all of them. Same risk, guarded on one side only.

So this is not another per-sender hold. It is one switch at the transport,
where `_apply_demo_redirect` already lives, and it is **on by default**:

    automated_email_mode = 'hold'   (default)  -- redirect to the admin
    automated_email_mode = 'live'              -- send to real recipients

In `hold`, every message routed through an automated sender is delivered to
the platform admin instead, with the intended recipient named in the
subject -- the same treatment a demo address gets, and for the same reason:
recipient resolution stays honest and reviewable, delivery does not reach
anybody. With no admin address it sends NOTHING and logs a blocked row,
because a message that can only go to the wrong person is not worth
attempting.

**What is held and what is not.** The hold applies to mail a SWEEP sends --
every digest, blast, reminder and money notice fired by the two scheduler
units. It deliberately does NOT apply to mail a person is sitting there
waiting for: a password reset, an address verification, an invitation they
just triggered. Holding those breaks the site for a real user with no
warning, which is a different kind of harm from the one this exists to
prevent. The line is drawn by `ALWAYS_LIVE`, and it is a short list on
purpose.

Flip it to `live` in Admin -> Platform Settings when real sends should
resume. Nothing here is a substitute for thinking before a restart; it is
what catches the time you don't.
"""
import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.dev_mail_hold")

SETTING = "automated_email_mode"
HOLD = "hold"
LIVE = "live"

#: Template keys a person is actively waiting on. These send for real even
#: while the hold is on, because withholding them breaks the site rather
#: than protecting anyone. Keep it short, and only for mail triggered by
#: somebody's own action in the same minute.
ALWAYS_LIVE = frozenset({
    "password_reset",
    # The email a NEW SIGNUP actually gets, carrying the verify link (the
    # 2026-08-15 welcome+verify merge). Without it, a hold diverted a real
    # signup's only way to verify to the admin with `[HELD -> them]` on the
    # subject, and nothing else would have shown it. Never bitten -- the
    # hold happened to be `live` whenever anyone signed up -- which is why
    # it survived to 2026-12-19.
    "welcome",
    "email_verification",
    # Matches no template; see the note on MANDATORY_NOTIFICATIONS.
    "verify_email",
})

_CACHE_TTL = 30.0
_cache = {"at": 0.0, "mode": None, "admin": None}


def mode(db=None) -> str:
    """`'hold'` or `'live'`. Defaults to HOLD, which is the safe direction.

    An unreadable setting also means HOLD: the failure mode of guessing
    `live` is mail to real people, and the failure mode of guessing `hold`
    is mail to the operator.
    """
    own = db is None
    if own:
        from backend.db import SessionLocal
        db = SessionLocal()
    try:
        raw = db.execute(text(
            "SELECT setting_value FROM platform_settings "
            " WHERE setting_key = :k"), {"k": SETTING}).scalar()
    except Exception as err:
        logger.warning("%s unreadable (%s) — holding", SETTING, err)
        return HOLD
    finally:
        if own:
            try:
                db.close()
            except Exception:
                pass
    return LIVE if str(raw or "").strip().lower() == LIVE else HOLD


def _refresh():
    import time
    now = time.monotonic()
    if _cache["mode"] is None or now - _cache["at"] > _CACHE_TTL:
        from backend.db import SessionLocal
        db = SessionLocal()
        try:
            from backend.services.demo_mail import admin_address
            _cache["mode"] = mode(db)
            _cache["admin"] = admin_address(db)
        finally:
            try:
                db.close()
            except Exception:
                pass
        _cache["at"] = now
    return _cache["mode"], _cache["admin"]


def redirect_for(template_key=None):
    """Where an automated message should actually go while the hold is on.

    `None` to deliver normally, `False` to send nothing at all, or an
    address to deliver there instead.
    """
    try:
        if template_key and str(template_key) in ALWAYS_LIVE:
            return None
        current, admin = _refresh()
        if current == LIVE:
            return None
        if not admin:
            logger.error("automated mail is HELD and there is no admin "
                         "address to divert it to; sending nothing")
            return False
        return admin
    except Exception as err:
        # Never let this check itself be the reason mail escapes. An
        # exception here means we could not establish that sending is
        # allowed, so it is not.
        logger.warning("automated-mail hold check failed (%s) — holding", err)
        return False


def label(intended):
    return f"[HELD -> {intended or 'unknown'}] "


def reset_cache():
    _cache["mode"] = None
    _cache["at"] = 0.0
