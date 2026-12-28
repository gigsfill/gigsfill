"""
Email service for GigsFill
Handles sending notification emails
"""
import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, Optional
import re
from backend.email_html_safe import (
    HTML_SAFE_KEYS as _HTML_SAFE_KEYS_SHARED,
    is_safe_key as _es_is_safe_key,
)
logger = logging.getLogger("gigsfill.email_service")

# Notification types whose default (when no explicit row exists in
# email_preferences) is OFF. All other types default to ON.
#
# Product policy (May 2026):
#   * Long-lead-time blast emails (4-week, 2-week) default OFF — these are
#     "calendar planning" emails that fire many times and many users find
#     spammy. Artists must opt in via user-profile → Notifications.
#   * Urgent blasts (1-week, 36-hour, cancellation blasts) default ON — these
#     are time-sensitive "this gig is starting soon / opened up" notifications
#     where missing one is a real cost (the artist might have wanted to book).
#     Aligned with the user-profile UI defaults in app/static/js/user-profile.js.
#
# Authoritative — both email_service.user_has_email_enabled() and the inline
# gates in backend/scheduler.py read this constant.
BLAST_OFF_DEFAULTS = frozenset({
    'venue_open_gig_4w',
    'venue_open_gig_2w',
})

# Mail a person is BLOCKED without, which no preference may suppress.
#
# `send_notification_email` consults `user_has_email_enabled` before it even
# looks for a template, so a stored `enabled = 0` row silently drops the
# send and the endpoint still answers "a reset link has been sent" -- the
# account is then unrecoverable, by its owner and by support, with no trace
# but an INFO line. Nobody has one of these switched off today, which is why
# it has never bitten; it is one row in `email_preferences` away.
#
# Deliberately NOT `dev_mail_hold.ALWAYS_LIVE`, which holds the same three
# keys today for a reason that only LOOKS the same. That list answers "do
# not divert this to the admin while the hold is on" -- an operational
# question about a developer setting. This one answers "a user may not turn
# this off" -- a product question about recovery. They coincide now and are
# free to diverge: a send urgent enough to escape the dev hold (a
# cancellation, say) is not therefore one a user may never decline. Keeping
# one list would make the next addition to either silently change the other.
# `tests/test_a_reset_email_cannot_be_switched_off.py` pins the overlap that
# does matter -- every recovery key belongs to both.
MANDATORY_NOTIFICATIONS = frozenset({
    'password_reset',
    # `welcome` IS the verification email. The 2026-08-15 change merged the
    # two -- a new signup receives exactly one message, and the verify link
    # is its primary CTA (`routes/auth.py:signup`, `_send_welcome_bg`).
    # `email_verification` below is only the RE-SEND template, so until
    # 2026-12-19 these lists covered the recovery mail a user can ASK for
    # and not the one they are actually given. Added after finding a live
    # `email_preferences` row with `welcome` disabled.
    'welcome',
    'email_verification',
    # Names no template and never has (checked back through the history of
    # `email_templates.py`). `verify_email` is the PAGE key in
    # `services/traffic_trails.py` and the handler name in `routes/auth.py`;
    # as a notification type it matches nothing, so it is a defensive alias
    # rather than coverage. Kept, and named as an alias in
    # `tests/test_a_reset_email_cannot_be_switched_off.py`, so the count
    # here is not read as protecting three things.
    'verify_email',
    # 2026-12-24. Not account recovery, but the same shape of claim: a
    # payer is REQUIRED to furnish the recipient's copy of a 1099-NEC, so
    # the recipient is owed it rather than having opted into it, and a
    # stored `email_preferences` row must not be able to suppress a tax
    # document. Note the asymmetry with `password_reset` above, which is
    # mandatory AND passes no `venue_id`: this one DOES pass one, so a
    # False return can legitimately mean "demo venue, held" and the route
    # must not fall back to a direct send on it.
    'tax_1099_issued',
})

# "No price set yet", as every surface renders it. Defined in
# `services.gig_pay` beside the three-state rule (NULL = unknown, 0 = free,
# else a figure); imported here because `render_template` has to recognize
# it to strip the "$" a template puts in front of it. A literal copy would
# be a fourth definition of the same word.
try:
    from backend.services.gig_pay import PAY_TBD as _PAY_TBD
except Exception:  # pragma: no cover - import cycle safety at boot
    _PAY_TBD = "TBD"

def _html_to_text(html: str) -> str:
    """A plain-text alternative for an HTML email.

    Every message here was multipart/alternative carrying only an HTML part —
    an alternative with nothing to alternate with. Mail that offers no text
    version is a mild spam signal on its own, and it is the version shown by
    watches, screen readers and anyone who has images and HTML turned off.

    Deliberately a small hand-rolled converter rather than a dependency: the
    input is our own templates, not arbitrary web pages, and a send must never
    fail because text generation did. Every caller treats a failure here as
    "skip the text part", not as an error.
    """
    import re
    from html import unescape

    if not html:
        return ""
    t = html
    # Drop anything that is not content. style/script bodies would otherwise
    # land in the text version as CSS.
    t = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", t)
    # Hidden elements too — chiefly the preheader, the line clients show beside
    # the subject. It is hidden for a reason; in the text version it just
    # repeats the headline, and it was arriving as the opening line.
    t = re.sub(r"(?is)<div[^>]*style=[\"\'][^\"\']*(?:display\s*:\s*none|mso-hide\s*:\s*all)"
               r"[^\"\']*[\"\'][^>]*>.*?</div>", " ", t)
    # Links become "text (url)" so the text version is actually usable — the
    # CTA is the whole point of some of these emails.
    def _link(m):
        href, inner = m.group(1).strip(), re.sub(r"(?s)<[^>]+>", "", m.group(2)).strip()
        if not inner:
            return href
        if href.startswith("mailto:") or href.rstrip("/") in inner:
            return inner
        return f"{inner} ({href})"
    t = re.sub(r"(?is)<a[^>]*href=[\"\']([^\"\']+)[\"\'][^>]*>(.*?)</a>", _link, t)
    # Block-level tags become line breaks before the rest are stripped.
    t = re.sub(r"(?i)<(br|/p|/div|/tr|/h[1-6]|/li)[^>]*>", "\n", t)
    t = re.sub(r"(?i)<li[^>]*>", "- ", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = unescape(t)
    t = t.replace("\u00a0", " ")
    # Collapse the whitespace a table-based email leaves behind: runs of
    # spaces, and runs of blank lines down to one.
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def site_base_url(db=None) -> str:
    """The public base URL, from platform_settings when we can reach it."""
    base = "https://gigsfill.com"
    try:
        if db is not None:
            from sqlalchemy import text as _t
            row = db.execute(_t("SELECT setting_value FROM platform_settings "
                                "WHERE setting_key='site_url'")).scalar()
        else:
            from backend.db import get_db_connection
            conn = get_db_connection()
            try:
                r = conn.execute("SELECT setting_value FROM platform_settings "
                                 "WHERE setting_key='site_url'").fetchone()
                row = r[0] if r else None
            finally:
                conn.close()
        if row:
            base = str(row).rstrip("/")
    except Exception:
        pass
    return base


def decorate_unsubscribe(msg, body_html, user_id, notification_type,
                         from_email, base_url=None):
    """Put the unsubscribe header and footer on a hand-built MIME message.

    `EmailService.send_notification_email` has done this since the Jul 2026
    audit, but the blasts don't go through it — `fire_cancelled_gig_blast`,
    `batch_blast` and `scheduler.send_email` each assemble their own
    MIMEMultipart and hand it straight to `_smtp_send`. So the one class of
    mail that most needs an unsubscribe — unsolicited notices about gigs an
    artist never asked about — was the only class shipping without one.

    Gmail and Yahoo have required one-click unsubscribe from bulk senders
    since February 2024, and the penalty does not land on the blasts: it
    lands on the sending domain, which also carries booking confirmations,
    contracts and payout notices.

    Returns the body with the footer injected. Never raises — a flyer blast
    failing because a token could not be minted would be a worse outcome
    than one sent without the header.
    """
    if not user_id or not notification_type:
        return body_html
    try:
        from backend.routes.unsubscribe import sign_unsubscribe_token
        token = sign_unsubscribe_token(int(user_id), str(notification_type))
    except Exception as e:
        logger.warning(f"unsub token mint failed user={user_id} "
                       f"type={notification_type}: {e}")
        token = None

    base = (base_url or site_base_url()).rstrip("/")
    if token:
        url = f"{base}/api/unsubscribe/{token}"
        msg["List-Unsubscribe"] = f"<{url}>, <mailto:{from_email}?subject=unsubscribe>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        if "/api/unsubscribe/" not in (body_html or ""):
            label = str(notification_type).replace("_", " ")
            footer = (
                '<div style="margin-top:32px;padding-top:20px;'
                'border-top:1px solid #e5e7eb;font-size:12px;color:#94a3b8;'
                'text-align:center;line-height:1.6;">'
                f'You are receiving this because you have <em>{label}</em> '
                'emails switched on in your GigsFill preferences. '
                f'<a href="{url}" style="color:#64748b;text-decoration:underline;">'
                'Unsubscribe from this type</a> · '
                f'<a href="{base}/app/user-profile.html?tab=email" '
                'style="color:#64748b;text-decoration:underline;">'
                'Manage all preferences</a></div>'
            )
            body_html = (body_html.replace("</body>", footer + "</body>", 1)
                         if "</body>" in (body_html or "")
                         else (body_html or "") + footer)
    else:
        msg["List-Unsubscribe"] = f"<mailto:{from_email}?subject=unsubscribe>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg["X-Mailer"] = "GigsFill"
    return body_html


def transport_needs_password() -> bool:
    """Does the live transport actually require an SMTP password?

    The Zoho Mail HTTPS API authenticates with OAuth tokens from `.env` and
    never looks at `platform_email_password`; only the SMTP fallback below
    does. Several call sites used to refuse to send when the password was
    blank, which was correct in the SMTP era and became a trap afterwards:
    clearing an unused credential would have silently stopped all platform
    mail, with the Zoho path never reached.
    """
    try:
        from backend.services import zoho_mail
        return not zoho_mail.is_configured()
    except Exception:
        return True


def _log_email(msg, status, transport, error=None, template_key=None, user_id=None):
    """Record one outbound message. Never raises.

    2026-11-13. Platform mail had no record outside journald, which
    rotates — so "what went out, when, and to whom" could not be answered
    a week later. This writes it where every send already passes.

    Its own short-lived session: `_smtp_send` is a module function with no
    request context, and borrowing a caller's session would tie the log
    row's fate to that caller's transaction (a booking that rolls back
    would erase the record of the mail it had already sent).

    Every failure here is swallowed. A message that was delivered but not
    recorded is a gap in an audit trail; a message not sent because the
    audit trail was unavailable is a broken product.
    """
    try:
        from backend.db import SessionLocal
        from backend.utils import utcnow_naive
        from sqlalchemy import text as _t
        db = SessionLocal()
        try:
            db.execute(_t("""
                INSERT INTO email_log
                    (sent_at, to_email, from_email, subject, template_key,
                     user_id, status, error, transport)
                VALUES (:at, :to, :frm, :subj, :tpl, :uid, :st, :err, :tr)"""),
                {"at": utcnow_naive(),
                 "to": (msg.get("To") if msg else None) or "",
                 "frm": (msg.get("From") if msg else None) or "",
                 "subj": (msg.get("Subject") if msg else None) or "",
                 "tpl": template_key, "uid": user_id, "st": status,
                 "err": (str(error)[:500] if error else None),
                 "tr": transport})
            db.commit()
        finally:
            db.close()
    except Exception as err:            # noqa: BLE001 — see docstring
        logger.warning("email_log write failed: %s", err)


def _apply_dev_hold(msg, template_key=None, user_id=None):
    """Divert automated mail to the admin while the hold is on.

    The companion to `_apply_demo_redirect`, in the same place and for the
    same reason: a guard belongs on every send path, not on the senders
    somebody remembered. 2026-12-01, after a scheduler restart mailed
    seventeen real artists a brand-new weekly email before the owner had
    read it -- *"make sure this never happens again while we're
    deve[loping]"*.

    It sits at the transport rather than in the digests because the thing
    that went wrong was not a digest. The venue digest WAS held back by
    hand; the artist digest was not, because it was not new -- and the
    change shipped with it turned seventeen people who had always received
    nothing into recipients. Any future sender has the same shape, so the
    guard cannot be per-sender.

    Returns False when the message must NOT be sent; True otherwise, with
    `msg` rewritten in place if a redirect applied. See
    `services/dev_mail_hold.py` for the setting and what is exempt.
    """
    try:
        from backend.services import dev_mail_hold as _hold
        _to = _hold.redirect_for(template_key)
    except Exception as err:                         # pragma: no cover
        logger.warning("automated-mail hold skipped: %s", err)
        return True
    if _to is None:
        return True
    _orig = msg.get("To") if msg else None
    if _to is False:
        _log_email(msg, "failed", "held",
                   "automated mail is held and there is no admin address",
                   template_key, user_id)
        logger.warning("HELD: not sending to %s — no admin address", _orig)
        return False
    if str(_orig or "").strip().lower() == str(_to).strip().lower():
        return True                                  # already the admin
    del msg["To"]
    msg["To"] = _to
    _subj = msg.get("Subject") or ""
    del msg["Subject"]
    msg["Subject"] = _hold.label(_orig) + _subj
    logger.info("HELD: %s would have gone to %s — delivering to %s",
                template_key or "(no template)", _orig, _to)
    return True


def _apply_demo_redirect(msg, template_key=None, user_id=None):
    """Point mail addressed to a demo account at the admin instead.

    Those addresses sit on a domain with no DNS record, so sending produces
    a 550 NXDOMAIN bounce and nothing else -- see services/demo_mail.py.

    Returns False when the message must NOT be sent (a demo address with no
    admin to redirect to); True when the caller may go ahead, with `msg`
    rewritten in place if a redirect applied.

    2026-11-13: lifted out of `_smtp_send` so the pooled senders can call it
    too. They bypass `_smtp_send` entirely, which left demo isolation on
    those paths resting on the fact that pooling is disabled whenever the
    Zoho API is configured -- i.e. on a transport being unavailable rather
    than on a guard. That is the shape of the near-miss on 2026-11-13, where
    a demo venue's reminder reached six real artists and only a broken
    transport stopped it. The guard belongs on every send path.
    """
    try:
        from backend.services import demo_mail as _dm
        _to_demo = _dm.redirect_for_address(msg.get("To") if msg else None)
        if _to_demo is False:
            _log_email(msg, "failed", "blocked",
                       "demo address and no admin to redirect to",
                       template_key, user_id)
            logger.warning("not sending to demo address %s — no admin address",
                           msg.get("To") if msg else None)
            return False
        if _to_demo:
            _orig = msg.get("To")
            del msg["To"]
            msg["To"] = _to_demo
            _subj = msg.get("Subject") or ""
            del msg["Subject"]
            msg["Subject"] = _dm.label(None, _orig) + _subj
            logger.info("demo address %s — delivering to %s instead",
                        _orig, _to_demo)
    except Exception as _dm_err:
        logger.warning("demo-address redirect skipped: %s", _dm_err)
    return True


def pooled_send(pool, msg, template_key=None, user_id=None):
    """Send `msg` over an already-open SMTP connection.

    The pooled senders (email_dispatch's cancellation batch, EmailService's
    batched notifications, admin_payments' action mail) reuse one SMTP
    session for a whole batch, so they cannot go through `_smtp_send`. That
    left each of them re-implementing the two things `_smtp_send` does
    around the actual delivery -- the demo redirect and the email_log row --
    and the redirect was missing from all three. One helper so a fourth
    pooled path cannot forget either.

    Raises whatever the pool raises, after logging the failure; callers
    already fall back to a per-call `_smtp_send`.
    """
    if not _apply_demo_redirect(msg, template_key, user_id):
        return False
    if not _apply_dev_hold(msg, template_key, user_id):
        return False
    try:
        pool.send_message(msg)
    except Exception as err:
        _log_email(msg, "failed", "smtp-pooled", err, template_key, user_id)
        raise
    _log_email(msg, "sent", "smtp-pooled", None, template_key, user_id)
    return True


def _smtp_send(server_host, port, username, password, msg,
               template_key=None, user_id=None):
    """Single chokepoint for outbound mail.

    Despite the name this is transport-agnostic. In production it goes out
    through the Zoho Mail HTTPS API, because DigitalOcean blocks outbound
    SMTP (25/465/587) from this droplet to every destination — Zoho, Gmail
    and Bluehost all time out identically and the local firewall is clean,
    so no SMTP port or provider gets around it. See
    `backend/services/zoho_mail.py`.

    The SMTP path below is kept for environments that can actually reach an
    SMTP server (local dev, or if the DO block is ever lifted). It handles
    port 465 (SSL), 587 (STARTTLS), and other ports (plain/try-STARTTLS).

    Everything that sends mail should call this rather than touching
    smtplib directly, so transport stays one decision in one place.
    """
    if not _apply_demo_redirect(msg, template_key, user_id):
        return
    if not _apply_dev_hold(msg, template_key, user_id):
        return

    try:
        from backend.services import zoho_mail
        if zoho_mail.is_configured():
            try:
                out = zoho_mail.send_message(msg)
            except Exception as err:
                _log_email(msg, "failed", "zoho", err, template_key, user_id)
                raise
            _log_email(msg, "sent", "zoho", None, template_key, user_id)
            return out
    except ImportError:
        pass

    try:
        _smtp_deliver(server_host, port, username, password, msg)
    except Exception as err:
        _log_email(msg, "failed", "smtp", err, template_key, user_id)
        raise
    _log_email(msg, "sent", "smtp", None, template_key, user_id)


def _smtp_deliver(server_host, port, username, password, msg):
    """The SMTP paths, unchanged — split out so the logging above reads as
    one decision rather than being repeated in three branches."""
    if port == 465:
        with smtplib.SMTP_SSL(server_host, port, timeout=15) as s:
            s.login(username, password)
            s.send_message(msg)
    elif port in (587, 2587):
        with smtplib.SMTP(server_host, port, timeout=15) as s:
            s.ehlo(); s.starttls(); s.ehlo()
            s.login(username, password)
            s.send_message(msg)
    else:
        with smtplib.SMTP(server_host, port, timeout=15) as s:
            s.ehlo()
            try: s.starttls(); s.ehlo()
            except Exception: pass
            s.login(username, password)
            s.send_message(msg)

def smtp_pooling_supported():
    """True when batching sends over one SMTP connection is worth attempting.

    False when mail leaves over an HTTP API, because there's no connection
    to pool — and on this droplet the pool open can't succeed anyway, so
    trying burns a 15s timeout per batch before falling back.
    """
    try:
        from backend.services import zoho_mail
        return not zoho_mail.is_configured()
    except ImportError:
        return True


def strip_dollar_before_tbd(body, variables):
    """Let a TBD value eat the "$" a template puts in front of it.

    Every gig email template writes the currency symbol itself --
    "${{pay}}" is the convention, which is why
    `email_dispatch.format_slot_pay_summary` returns "200.00" and not
    "$200.00". A gig with no figure set renders that variable as
    `gig_pay.PAY_TBD`, and "$TBD" is a currency with a name.

    Fixed here rather than in the ~75 templates: one rule versus an editing
    pass that every future template can forget. Key-agnostic on purpose --
    `{{pay}}`, `{{pay_display}}`, `{{total}}` and the per-lineup rows all
    reach this, and any of them can be the absent one.

    Shared by all THREE renderers (2026-11-20). `backend/scheduler.py` and
    `backend/payout_scheduler.py` each have their own, and until they
    imported this one, fixing a sender in either to answer TBD would have
    mailed "$TBD".
    """
    for key, value in (variables or {}).items():
        if str(value if value is not None else '') == _PAY_TBD:
            body = body.replace("$" + "{{" + str(key) + "}}", _PAY_TBD)
    return body


class EmailService:
    """Handles email sending and template processing"""
    
    def __init__(self, db):
        self.db = db
        # v97: Load SMTP settings from database
        from sqlalchemy import text
        
        # Default values
        self.smtp_server = "smtp.gmail.com"
        self.smtp_port = 587
        self.smtp_username = ""
        self.smtp_password = ""
        self.from_email = "noreply@gigsfill.com"
        self.from_name = ""
        self.enabled = False
        
        try:
            # Load SMTP settings from database
            settings = {}
            # v97: Fixed - look for BOTH naming conventions
            results = db.execute(
                text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key LIKE '%smtp%' OR setting_key LIKE '%email%'")
            ).fetchall()
            
            for row in results:
                settings[row[0]] = row[1]
            
            
            # v97: Check for BOTH naming conventions (platform_* and smtp_*)
            # Platform email (primary)
            if settings.get('platform_email'):
                self.smtp_username = settings['platform_email']
                self.from_email = settings['platform_email']
            elif settings.get('smtp_email'):
                self.smtp_username = settings['smtp_email']
                self.from_email = settings['smtp_email']
            
            # From name for display (e.g. "GigsFill Booking")
            if settings.get('platform_email_from_name'):
                self.from_name = settings['platform_email_from_name']
            
            # Platform password
            if settings.get('platform_email_password'):
                self.smtp_password = settings['platform_email_password']
            elif settings.get('smtp_password'):
                self.smtp_password = settings['smtp_password']
            
            # SMTP server
            if settings.get('platform_smtp_server'):
                self.smtp_server = settings['platform_smtp_server']
            elif settings.get('smtp_server'):
                self.smtp_server = settings['smtp_server']
            
            # SMTP port
            if settings.get('platform_smtp_port'):
                self.smtp_port = int(settings['platform_smtp_port'])
            elif settings.get('smtp_port'):
                self.smtp_port = int(settings['smtp_port'])
            
            # Enable if we have a username, and a password only when the
            # live transport actually needs one.
            #
            # 2026-10-14: this was the FOURTH copy of the blank-password trap
            # and the one that mattered. Three guards were fixed earlier the
            # same day (email_service:473, scheduler:314, scheduler:1809) and
            # this one was missed, so with `platform_email_password` empty the
            # whole EmailService went `enabled = False` and every send through
            # it logged "SKIPPED - email not enabled" and returned True-ish
            # silence. That is the path email_dispatch uses, which is booking
            # and cancellation mail. The Zoho HTTPS API authenticates with
            # OAuth from .env and never reads this password.
            if self.smtp_username and (self.smtp_password
                                       or not transport_needs_password()):
                self.enabled = True
            else:
                # Loud on purpose. The 40-hour outage on 2026-10-13/14 was not
                # caused by the bug alone but by the bug being quiet: the only
                # trace was an INFO line nobody greps. A platform that cannot
                # send mail cannot verify a signup, confirm a booking or tell
                # anyone a gig was cancelled, so this is an ERROR.
                logger.error(
                    "EMAIL DISABLED - nothing will be sent. username=%s "
                    "password_set=%s zoho_configured=%s. If zoho_configured is "
                    "True this is a bug in the enablement check, not a config "
                    "problem: the Zoho HTTPS API does not use the password.",
                    self.smtp_username or "(none)",
                    bool(self.smtp_password),
                    not transport_needs_password())

        except Exception as e:
            self.enabled = False
            logger.error("EMAIL DISABLED - EmailService failed to configure: %s", e)
    
    def get_template(self, notification_type: str) -> Optional[Dict[str, str]]:
        """Get email template for notification type"""
        from sqlalchemy import text
        
        # Try template_key column first (primary column in schema)
        try:
            result = self.db.execute(
                text("""
                    SELECT subject, body 
                    FROM email_templates 
                    WHERE template_key = :type
                    LIMIT 1
                """),
                {"type": notification_type}
            ).mappings().first()
            
            if result:
                return dict(result)
        except Exception as e:
            try:
                self.db.rollback()
            except:
                pass
        
        # A `notification_type` lookup used to sit here, "if it exists".
        # It does not: `email_templates` has one key column and production
        # has never had a second. So in the only case this block was
        # reached -- a key with no DB row -- it raised `no such column`,
        # its `except` called `self.db.rollback()` on the CALLER's session,
        # and only then did the in-memory fallback below run. A handler
        # that rolls back discards whatever the caller had in flight, which
        # is the mirror of the "never commit in an error handler" rule, and
        # it ran on every newly-added template that had not been migrated.
        # Removed 2026-12-18; the in-memory fallback is now reached
        # directly. See tests/test_the_template_table_has_one_key_column.py.

        # Final fallback: use in-memory TEMPLATES dict (catches newly added templates
        # that haven't been migrated to the DB yet via email_templates.py)
        try:
            from backend.email_templates import TEMPLATES
            if notification_type in TEMPLATES:
                t = TEMPLATES[notification_type]
                return {"subject": t.get("subject", ""), "body": t.get("body", "")}
        except Exception:
            pass

        return None
    
    # Audit fix (May 2026 part 5): centralized HTML-escape on template
    # substitution. Keys that legitimately contain trusted HTML markup
    # (links, line-break re-introduction, etc.) are listed here as the
    # explicit allowlist. Everything else — including venue_name,
    # artist_name, gig notes, cancellation_reason, inviter_name — gets
    # `html.escape()` before substitution, closing the class of
    # XSS-shape / layout-breakage bugs that previously let venue or
    # artist self-set text inject raw HTML into every email.
    # The allowlist itself lives in `backend/email_html_safe.py`, shared
    # by all four template renderers. Three hand-copied sets drifted
    # three times; see that module for the incidents.
    _HTML_SAFE_KEYS = _HTML_SAFE_KEYS_SHARED

    def render_template(self, template: str, variables: Dict[str, str]) -> str:
        """Replace {{variable}} placeholders with actual values.
        Supports {{#var}}...{{/var}} conditional blocks (rendered only when var is truthy).
        HTML-escapes every value EXCEPT keys in _HTML_SAFE_KEYS."""
        import re
        import html as _html
        result = template
        # Process {{#var}}...{{/var}} blocks first
        def _replace_block(m):
            key = m.group(1)
            inner = m.group(2)
            val = variables.get(key, '')
            return inner if val else ''
        result = re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _replace_block, result, flags=re.DOTALL)

        # "TBD" EATS THE "$" IN FRONT OF IT (2026-11-20).
        #
        # Every gig email template writes the currency symbol itself --
        # "${{pay}}" is the convention, which is why
        # `email_dispatch.format_slot_pay_summary` deliberately returns
        # "200.00" and not "$200.00". A gig with no figure set now renders
        # that variable as `gig_pay.PAY_TBD`, and "$TBD" is a currency with
        # a name. Nine templates carry that shape today and more will;
        # fixing it here rather than in them is the difference between one
        # rule and an editing pass that a new template can forget.
        #
        # Deliberately not limited to `pay`: `{{pay}}`, `{{total}}`,
        # `{{amount}}` and the per-lineup rows all reach this loop, and any
        # of them can be the absent one.
        result = strip_dollar_before_tbd(result, variables)

        # Then replace plain {{variable}} placeholders
        for key, value in variables.items():
            placeholder = f"{{{{{key}}}}}"
            raw = str(value or '')
            # `is_safe_key` honors HTML_SAFE_SUFFIXES as well as the named
            # set; bare membership ignored half the rule. See the note in
            # scheduler.render_template (2026-12-01).
            if _es_is_safe_key(key):
                rendered = raw
            else:
                rendered = _html.escape(raw, quote=False)
            result = result.replace(placeholder, rendered)
        return result
    
    def user_has_email_enabled(self, user_id: int, notification_type: str) -> bool:
        """Check if user has this email notification enabled"""
        from sqlalchemy import text
        
        # v97: Fixed table name - was checking user_email_preferences but should be email_preferences
        # Account recovery is not a preference. Asked BEFORE the lookup so no
        # stored row, and no later edit to the defaults below, can strand
        # somebody outside their own account. See MANDATORY_NOTIFICATIONS.
        if notification_type in MANDATORY_NOTIFICATIONS:
            return True

        result = self.db.execute(
            text("""
                SELECT enabled 
                FROM email_preferences 
                WHERE user_id = :user_id AND notification_type = :type
            """),
            {"user_id": user_id, "type": notification_type}
        ).scalar()
        
        # Default to True if no preference set, EXCEPT blast types default to OFF
        # (BLAST_OFF_DEFAULTS is the canonical list — see top of this file).
        if result is None:
            return notification_type not in BLAST_OFF_DEFAULTS
        return bool(result)
    
    def _alert_admin_smtp_failure(self, failed_to: str, notification_type: str, error: str):
        """Send an alert to admin when SMTP fails — uses a separate direct SMTP call
        so the alert itself doesn't recurse. Throttled to once per 15 minutes.

        Audit fix (May 2026 part 4): also send to the `admin_alert_email`
        platform setting if configured (an out-of-band address). If the
        SMTP outage is Gmail-side, the alert to self.smtp_username can
        never reach the operator — an alternate Inbox is the safety net.
        """
        import time
        now = time.time()
        # Class-level throttle so we don't spam admin with every failed email
        last = getattr(EmailService, '_last_smtp_alert', 0)
        if now - last < 900:  # 15 minutes
            return
        EmailService._last_smtp_alert = now
        try:
            from email.mime.text import MIMEText
            from email.mime.multipart import MIMEMultipart
            if not self.smtp_username or (transport_needs_password()
                                          and not self.smtp_password):
                return
            recipients = [self.smtp_username]
            try:
                from sqlalchemy import text as _t
                row = self.db.execute(_t(
                    "SELECT setting_value FROM platform_settings "
                    "WHERE setting_key = 'admin_alert_email'"
                )).scalar()
                if row and row.strip() and row.strip() != self.smtp_username:
                    recipients.append(row.strip())
            except Exception:
                pass
            msg = MIMEMultipart("alternative")
            msg['From'] = self.from_email or self.smtp_username
            msg['To']   = ", ".join(recipients)
            msg['Subject'] = '⚠️ GigsFill SMTP Failure Alert'
            # Audit fix (May 2026 part 5): escape the failed-recipient, type and
            # error text. A maliciously crafted email address (or a downstream
            # SMTP error containing raw HTML) would otherwise render as live
            # markup in the admin's inbox.
            import html as _html
            _to_esc = _html.escape(failed_to or "")
            _type_esc = _html.escape(notification_type or "")
            _err_esc = _html.escape(str(error) if error else "")
            body = f"""<p>An email failed to send on GigsFill.</p>
<ul>
  <li><b>To:</b> {_to_esc}</li>
  <li><b>Type:</b> {_type_esc}</li>
  <li><b>Error:</b> {_err_esc}</li>
</ul>
<p>Check Admin → Logs for details. If Gmail is blocking sends, check account security alerts.</p>"""
            msg.attach(MIMEText(body, 'html'))
            # send to each recipient (one connection per recipient is fine here
            # given the 15-min throttle and ≤2 recipients).
            for rcpt in recipients:
                try:
                    msg.replace_header('To', rcpt)
                    _smtp_send(self.smtp_server, self.smtp_port, self.smtp_username, self.smtp_password, msg)
                except Exception:
                    continue
            logger.info(f"Admin SMTP failure alert sent to {len(recipients)} recipient(s)")
        except Exception:
            pass  # Don't recurse or crash on alert failure

    def send_notification_email(
        self,
        user_email: str,
        user_id: int,
        notification_type: str,
        variables: Dict[str, str],
        _smtp_server=None,
        venue_id=None
    ) -> bool:
        """Send notification email to user. Pass _smtp_server to reuse an open connection.

        `venue_id` IS THE DEMO GUARD, and it is passed at the
        ARTIST-facing call sites only (2026-12-04).

        At a venue flagged `is_test` the message is delivered to the
        platform admin with the real recipient named in the subject --
        `services/demo_mail`, the owner's rule: *"only admin user gets
        emails from these sites"*. The three waitlist senders had no such
        guard, so a demo venue's cancellation could offer a real
        musician a slot at a room that does not exist, which is the leak
        `fire_cancelled_gig_blast` paid for the same day.

        Omitted means "deliver normally", which is correct for everything
        addressed to a venue's own team and for the whole
        transactional side -- a booking confirmation at any venue has to
        reach the people on the gig. So this is a decision per call site,
        and the registry in
        `tests/test_demo_venue_never_mails_real_artists.py` is where a new
        artist-facing sender declares itself.
        """
        import sys
        
        
        # Check if email is enabled
        if not self.enabled:
            logger.error("EMAIL DROPPED - '%s' to %s was not sent: EmailService "
                         "is disabled (server=%s, port=%s, user=%s)",
                         notification_type, user_email, self.smtp_server,
                         self.smtp_port, self.smtp_username)
            return False
        
        # Check user preferences
        if not self.user_has_email_enabled(user_id, notification_type):
            logger.info(f"SKIPPED - user {user_id} has {notification_type} disabled")
            return False
        
        # Get template
        template = self.get_template(notification_type)
        if not template:
            logger.info(f"SKIPPED - no template found for '{notification_type}'")
            return False
        
        # WHERE A DEMO VENUE'S MAIL ACTUALLY GOES. Resolved before the
        # message is built, so a held send costs no render and no token.
        #
        # The user-preference check above deliberately still runs against
        # the REAL recipient: if that artist has this email switched off
        # they would never have received it, so the redirected copy must
        # not appear either. The redirect changes WHERE a message goes,
        # never WHETHER one was due.
        _demo_label = None
        if venue_id:
            try:
                from backend.services import demo_mail as _dm
                _redirect = _dm.redirect_for_venue(self.db, venue_id)
            except Exception as _de:
                # Hold rather than guess: a demo venue is the case this
                # exists for, so an unreadable answer must not deliver.
                logger.error("demo-venue check failed venue=%s for '%s' to "
                             "%s: %s - not sending", venue_id,
                             notification_type, user_email, _de)
                return False
            if _redirect is False:
                logger.error("venue %s is a demo and there is no admin "
                             "address to redirect to - '%s' to %s not sent",
                             venue_id, notification_type, user_email)
                return False
            if _redirect:
                logger.info("venue %s is a demo - '%s' delivered to %s "
                            "instead of %s", venue_id, notification_type,
                            _redirect, user_email)
                _demo_label = _dm.label(
                    (variables or {}).get("artist_name"), user_email)
                user_email = _redirect

        # Jul 2026 audit (E-H2): RFC 8058 one-click unsubscribe. Mint a
        # per-(user, notification_type) HMAC-signed token so the header
        # link is verifiable server-side without a DB lookup, valid for
        # 90 days (older emails' links keep working). Also inject a
        # visible footer link so recipients whose client doesn't fire
        # the one-click POST still have an obvious out — Gmail/Yahoo
        # bulk-sender rules (Feb 2024) require both.
        #
        # MINTED BEFORE THE RENDER since 2026-12-16, so `{{unsubscribe_url}}`
        # is a variable a template body may use. Two live templates already
        # did -- `artist_payment_arrangement_changed` ("Email settings") and
        # `venue_payment_arrangement_reminder` ("Turn these off") -- and
        # nothing supplied it, so the rendered body carried
        # `href="{{unsubscribe_url}}"` LITERALLY: render_template replaces a
        # placeholder only for keys present in `variables`, and leaves the
        # braces in place otherwise. Both emails therefore shipped a dead
        # opt-out link AND the appended footer below, because the "body
        # already has one" test looks for `/api/unsubscribe/` and the
        # unsubstituted placeholder is not that. Supplied HERE rather than at
        # the two call sites for the reason MANDATORY_NOTIFICATIONS lives in
        # the resolver: a carve-out at one call site is one caller deep, and
        # this is the only place that knows the recipient AND the type.
        try:
            from backend.routes.unsubscribe import sign_unsubscribe_token
            _unsub_token = sign_unsubscribe_token(user_id, notification_type)
        except Exception as _e:
            logger.warning(f"unsub token mint failed for user={user_id} type={notification_type}: {_e}")
            _unsub_token = None
        _base_url = "https://gigsfill.com"
        try:
            from sqlalchemy import text as _es_text
            _url_row = self.db.execute(
                _es_text("SELECT setting_value FROM platform_settings WHERE setting_key='site_url'")
            ).scalar()
            if _url_row:
                _base_url = str(_url_row).rstrip("/")
        except Exception:
            pass
        _unsub_url = f"{_base_url}/api/unsubscribe/{_unsub_token}" if _unsub_token else None

        # Render template
        #
        # A COPY, never the caller's dict: `billing_mode` builds one
        # `variables` and reuses it for every user on the entity, so mutating
        # it would give the whole venue or band the FIRST recipient's token --
        # an opt-out link that unsubscribes somebody else.
        _render_vars = dict(variables or {})
        if _unsub_url:
            _render_vars["unsubscribe_url"] = _unsub_url
        subject = self.render_template(template['subject'], _render_vars)
        body = self.render_template(template['body'], _render_vars)
        if _demo_label:
            # After the render, or the prefix goes through the escaper.
            subject = _demo_label + subject

        # Inject a visible footer link into the body — placed just
        # before </body> if present, otherwise appended. Idempotent:
        # skip if the body already includes a `/api/unsubscribe/` link
        # (so we don't double-inject for templates that already have it).
        if _unsub_url and "/api/unsubscribe/" not in body:
            _footer = (
                '<div style="margin-top:32px;padding-top:20px;border-top:1px solid #e5e7eb;'
                'font-size:12px;color:#94a3b8;text-align:center;line-height:1.6;">'
                f'You are receiving this because you enabled the <em>{notification_type.replace("_"," ")}</em> '
                'email in your GigsFill preferences. '
                f'<a href="{_unsub_url}" style="color:#64748b;text-decoration:underline;">Unsubscribe from this type</a> '
                f'· <a href="{_base_url}/app/user-profile.html?tab=email" style="color:#64748b;text-decoration:underline;">Manage all preferences</a>'
                '</div>'
            )
            if "</body>" in body:
                body = body.replace("</body>", _footer + "</body>", 1)
            else:
                body = body + _footer

        try:
            # Create message — use "alternative" not "mixed" to avoid Outlook paperclip
            msg = MIMEMultipart("alternative")
            if self.from_name:
                from email.utils import formataddr
                msg['From'] = formataddr((self.from_name, self.from_email))
            else:
                msg['From'] = self.from_email
            msg['To'] = user_email
            msg['Subject'] = subject
            msg['X-Mailer'] = 'GigsFill'
            # RFC 8058: header MUST be an HTTPS URL for List-Unsubscribe-Post
            # to be honored. `mailto:` alone isn't sufficient for Gmail
            # promotions/inbox categorization anymore. Include both so
            # older clients that only understand mailto still work.
            if _unsub_url:
                msg['List-Unsubscribe'] = f'<{_unsub_url}>, <mailto:{self.from_email}?subject=unsubscribe>'
                msg['List-Unsubscribe-Post'] = 'List-Unsubscribe=One-Click'
            else:
                # Fallback: keep the original mailto-only header if token
                # minting somehow failed. Better than dropping the header
                # entirely.
                msg['List-Unsubscribe'] = f'<mailto:{self.from_email}?subject=unsubscribe>'
                msg['List-Unsubscribe-Post'] = 'List-Unsubscribe=One-Click'
            try:
                _text = _html_to_text(body)
                if _text:
                    msg.attach(MIMEText(_text, 'plain'))
            except Exception:
                pass
            msg.attach(MIMEText(body, 'html'))
            
            logger.info(f"Sending to {user_email} via {self.smtp_server}:{self.smtp_port} from {self.from_email}")
            
            # Send email — reuse connection if provided
            if _smtp_server is not None:
                # A pooled connection bypasses the transport function, so
                # the demo redirect and the log row both have to come from
                # pooled_send. False means the message was deliberately not
                # sent (demo address, no admin to redirect to).
                if not pooled_send(_smtp_server, msg,
                                   notification_type, user_id):
                    return False
            else:
                _smtp_send(self.smtp_server, self.smtp_port, self.smtp_username,
                           self.smtp_password, msg,
                           template_key=notification_type, user_id=user_id)
            
            logger.info(f"SUCCESS - sent to {user_email}")
            
            # Also dispatch SMS if user has it enabled -- but NOT when
            # this was redirected. A text to the real musician's phone
            # about a demo venue's gig is the same leak the redirect just
            # closed, by a transport the redirect does not reach
            # (`sms_service.notify_entity`). Texting is off at the
            # platform switch today, which is exactly why this would have
            # gone unnoticed.
            if not _demo_label:
                self._dispatch_sms(user_id, notification_type, variables)
            
            return True
            
        except Exception as e:
            logger.error(f"FAILED to send to {user_email}: {e}")
            # Alert admin on SMTP failures so silent failures are noticed
            self._alert_admin_smtp_failure(user_email, notification_type, str(e))
            # Still try SMS even if email fails -- unless redirected, for
            # the reason above.
            if not _demo_label:
                self._dispatch_sms(user_id, notification_type, variables)
            return False
    
    def _dispatch_sms(self, user_id: int, notification_type: str, variables: dict):
        """Send a parallel SMS via the user's carrier email-to-SMS gateway,
        gated by sms_preferences. Re-enabled Jun 2026 — labelled
        experimental in the UI because carrier gateway deliverability is
        inconsistent (AT&T, Verizon have started filtering automated
        relays). Twilio is the planned long-term replacement; until that
        ships this provides best-effort SMS for users who opt in. Each
        send failure is logged but never bubbles up — SMS is strictly an
        add-on to email, never the primary channel."""
        try:
            from sqlalchemy import text as sa_text
            user_row = self.db.execute(
                sa_text("SELECT phone, sms_carrier FROM users WHERE id = :uid"),
                {"uid": user_id}
            ).mappings().first()
            if not user_row or not user_row.get("phone") or not user_row.get("sms_carrier"):
                return
            from backend.sms_service import SmsService
            sms = SmsService(self.db)
            sms.send_sms(
                user_id=user_id,
                phone=user_row["phone"],
                carrier=user_row["sms_carrier"],
                notification_type=notification_type,
                variables=variables
            )
        except Exception as e:
            logger.error(f"[EmailService] SMS dispatch error for user={user_id} type={notification_type}: {e}")

    def _render_template_key(self, template_key: str, variables: dict) -> str:
        """Render a template by key with variables, returning HTML body."""
        template = self.get_template(template_key)
        if not template:
            return ''
        return self.render_template(template['body'], variables)

    def _send_raw(self, to_email: str, subject: str, html_body: str,
                  template_key: str = None) -> bool:
        """Send a raw HTML email (bypasses user preference checks). For non-registered users."""
        if not self.enabled:
            logger.error("EMAIL DROPPED - raw send to %s: EmailService is disabled",
                         to_email)
            return False
        try:
            from email.mime.multipart import MIMEMultipart as _MIME
            from email.mime.text import MIMEText as _Text
            msg = _MIME("alternative")  # "alternative" prevents Outlook paperclip icon
            msg['Subject'] = subject
            if self.from_name:
                from email.utils import formataddr
                msg['From'] = formataddr((self.from_name, self.from_email))
            else:
                msg['From'] = self.from_email
            msg['To'] = to_email
            msg.attach(_Text(html_body, 'html'))
            import smtplib as _smtp
            # Named so the `email_log` row is filed under the template the
            # caller rendered -- these raw senders are handed a finished
            # subject and body, so only the caller knows the key.
            _smtp_send(self.smtp_server, self.smtp_port, self.smtp_username,
                       self.smtp_password, msg, template_key=template_key)
            return True
        except Exception as e:
            logger.error(f"_send_raw FAILED to {to_email}: {e}")
            return False

    def _send_raw_to(self, to_email: str, subject: str, html_body: str) -> bool:
        """Alias for _send_raw (used for admin notifications)."""
        return self._send_raw(to_email, subject, html_body)


    def _send_raw_email(self, to_email: str, subject: str, html_body: str,
                        template_key: str = None) -> bool:
        """Send a raw HTML email without adding any wrapper"""
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        if not self.enabled:
            logger.error("EMAIL DROPPED - raw email to %s was not sent: "
                         "EmailService is disabled", to_email)
            return False

        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        if self.from_name:
            from email.utils import formataddr
            msg['From'] = formataddr((self.from_name, self.from_email))
        else:
            msg['From'] = self.from_email
        msg['To'] = to_email
        # Text first: multipart/alternative is ordered least- to most-preferred,
        # so the HTML part has to come last or clients show the plain text.
        try:
            _text = _html_to_text(html_body)
            if _text:
                msg.attach(MIMEText(_text, 'plain'))
        except Exception:
            pass                       # a send must not fail over the text part
        msg.attach(MIMEText(html_body, 'html'))
        
        # Why the last send failed, for callers that need to tell a dead
        # address from a bad moment. The bool return is unchanged, so nothing
        # that ignores this is affected. (2026-10-05)
        self.last_error = None
        self.last_error_permanent = False
        try:
            _smtp_send(self.smtp_server, self.smtp_port, self.smtp_username,
                       self.smtp_password, msg, template_key=template_key)
            logger.info(f"Raw email sent to {to_email}: {subject}")
            return True
        except Exception as e:
            import smtplib as _smtp
            # A refused recipient is the address being wrong; everything else
            # — timeouts, auth, the network — is this moment being wrong, and
            # is worth retrying. Same split the artist-invite path uses.
            self.last_error_permanent = isinstance(
                e, (_smtp.SMTPRecipientsRefused, _smtp.SMTPDataError, _smtp.SMTPSenderRefused))
            self.last_error = str(e)[:240]
            logger.error(f"Raw email FAILED to {to_email}: {e}")
            return False
