"""
SMS service for GigsFill
Sends text messages via carrier email-to-SMS gateways using existing SMTP
"""
import smtplib
import logging
import re
from email.mime.text import MIMEText
from typing import Optional, Dict
def _needs_pw():
    """Does the live transport need an SMTP password? See
    email_service.transport_needs_password -- False whenever the Zoho
    Mail HTTPS API is configured, which is production."""
    try:
        from backend.email_service import transport_needs_password
        return transport_needs_password()
    except Exception:
        return True


logger = logging.getLogger("gigsfill.sms_service")


def texting_enabled(db):
    """The admin master switch for SMS (Platform Settings -> Text Settings).

    2026-11-18: this gated only the SETUP UI. `/api/public/texting-status`
    hides the carrier picker in the profile when it is off, but nothing on
    the SEND path read it -- so a user who had already stored a carrier and
    ticked a Text toggle kept getting messages after the owner switched
    texting off. The switch that turns the feature off has to turn the
    sending off, and this is the single place every sender passes through
    (`SmsService.enabled`).

    Default and failure are both OFF, matching
    `/api/public/texting-status`: SMS is an add-on to email, never the only
    copy of anything, so silence is the safe answer.
    """
    try:
        from sqlalchemy import text as sa_text
        row = db.execute(sa_text(
            "SELECT setting_value FROM platform_settings "
            "WHERE setting_key = 'texting_enabled'"
        )).fetchone()
        return bool(row and str(row[0]).strip().lower() in ('true', '1', 'yes'))
    except Exception:
        return False


# Gateways that no longer exist (2026-11-18).
#
# Verizon decommissioned email-to-text. A message to one now bounces:
#
#   550 - 5.1.0 Blocked. Decommission of Email to Text Vtext/VZWPix.
#   Contact your Verizon sales rep to learn about Enterprise Messaging
#   (EMAG) used for large volumes of business SMS/MMS. AUP#MXRT
#
# Which takes `verizon`, `xfinity` and `visible` with it -- all three ride
# vtext.com. We do not try, because every attempt costs a bounce to the
# platform's own From address, and a bounce is the only thing the recipient
# never sees: the owner learnt this feature was dead from the bounce mail,
# not from anything on screen.
#
# Real SMS for these numbers needs a paid A2P rail (Twilio, or Verizon's own
# EMAG) -- a decision, not a patch. Until then those carriers are OFF, said
# plainly in the picker, and their users get email, which is the channel
# everything important already goes out on.
DEAD_GATEWAYS = {
    "vtext.com": "Verizon shut down email-to-text in 2026. Pick email "
                 "notifications instead, or contact us about SMS.",
    "vzwpix.com": "Verizon shut down email-to-text in 2026. Pick email "
                  "notifications instead, or contact us about SMS.",
}

# Carrier email-to-SMS gateways
CARRIER_GATEWAYS = {
    'att':        'txt.att.net',
    'tmobile':    'tmomail.net',
    'verizon':    'vtext.com',
    'sprint':     'messaging.sprintpcs.com',
    'uscellular': 'email.uscc.net',
    'cricket':    'sms.cricketwireless.net',
    'boost':      'sms.myboostmobile.com',
    'googlefi':   'msg.fi.google.com',
    'metro':      'mymetropcs.com',
    'xfinity':    'vtext.com',
    'visible':    'vtext.com',
    'mint':       'tmomail.net',
}

# Human-readable carrier names for UI
CARRIER_NAMES = {
    'att':        'AT&T',
    'tmobile':    'T-Mobile',
    'verizon':    'Verizon',
    'sprint':     'Sprint',
    'uscellular': 'US Cellular',
    'cricket':    'Cricket',
    'boost':      'Boost Mobile',
    'googlefi':   'Google Fi',
    'metro':      'Metro by T-Mobile',
    'xfinity':    'Xfinity Mobile',
    'visible':    'Visible',
    'mint':       'Mint Mobile',
}

def live_carriers():
    """The carriers a user can actually be reached on, for the picker.

    Returns [{value, label}] sorted by label, with the dead gateways left
    out -- offering a choice that cannot work is how somebody ends up
    believing their phone will buzz.
    """
    return sorted(
        ({"value": k, "label": CARRIER_NAMES.get(k, k)}
         for k, domain in CARRIER_GATEWAYS.items()
         if domain not in DEAD_GATEWAYS),
        key=lambda c: c["label"].lower())


def dead_carriers():
    """The ones that are gone, with the reason, so a user whose carrier was
    switched off is told rather than left wondering."""
    return sorted(
        ({"value": k, "label": CARRIER_NAMES.get(k, k),
          "reason": DEAD_GATEWAYS[domain]}
         for k, domain in CARRIER_GATEWAYS.items()
         if domain in DEAD_GATEWAYS),
        key=lambda c: c["label"].lower())


# Short SMS templates (max ~155 chars to leave room for carrier overhead)
SMS_TEMPLATES = {
    'artist_gig_booked':         'GigsFill: You booked a gig at {venue_name} on {date} at {start_time}. Pay: ${pay}',
    'artist_gig_cancelled':      'GigsFill: Your gig at {venue_name} on {date} has been cancelled.',
    'artist_preferred_request':   'GigsFill: Preferred request sent to {venue_name}.',
    'artist_preferred_approved':  'GigsFill: {venue_name} approved you as preferred artist!',
    'artist_preferred_denied':    'GigsFill: {venue_name} denied your preferred artist request.',
    'artist_preferred_revoked':   'GigsFill: {venue_name} revoked your preferred status.',
    'venue_gig_booked':          'GigsFill: {artist_name} booked a gig on {date} at {start_time}. Pay: ${pay}',
    'venue_gig_cancelled':       'GigsFill: {artist_name} cancelled gig on {date} at {venue_name}.',
    'venue_preferred_request':    'GigsFill: {artist_name} requested preferred status at {venue_name}.',
    'venue_preferred_approved':   'GigsFill: You approved {artist_name} as preferred artist.',
    'venue_preferred_denied':     'GigsFill: You denied {artist_name} preferred request.',
    'venue_preferred_revoked':    'GigsFill: You revoked preferred status for {artist_name}.',
    'venue_payment_charged':     'GigsFill: ${total_charged} charged for {artist_name} gig on {date}.',
    'artist_payment_sent':       'GigsFill: ${payout_amount} payout sent for {venue_name} gig on {date}!',
    # An ACH debit is not a charge yet -- it clears over a few business
    # days, and the artist is paid at that point, so the wording cannot be
    # the card one. It rides the `venue_payment_charged` PREFERENCE (see
    # `pref_type` on send_sms): that is the toggle the ACH email already
    # uses, and the profile UI offers no switch of its own for this.
    'venue_ach_processing':      'GigsFill: ${total_charged} bank payment started for {artist_name} gig on {date}. Clears in a few business days.',
}


class SmsService:
    """Sends SMS via carrier email-to-SMS gateways using SMTP"""

    def __init__(self, db):
        self.db = db
        from sqlalchemy import text as sa_text

        # Reuse SMTP config from platform_settings (same as EmailService)
        self.smtp_server = ""
        self.smtp_port = 587
        self.smtp_username = ""
        self.smtp_password = ""
        self.from_email = "noreply@gigsfill.com"
        self.enabled = False

        try:
            settings = {}
            results = db.execute(
                sa_text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key LIKE '%smtp%' OR setting_key LIKE '%email%'")
            ).fetchall()
            for row in results:
                settings[row[0]] = row[1]

            self.smtp_server = settings.get('platform_smtp_server') or settings.get('platform_email_smtp_server') or settings.get('smtp_server') or ''
            port_str = settings.get('platform_smtp_port') or settings.get('platform_email_smtp_port') or settings.get('smtp_port') or '587'
            self.smtp_port = int(port_str)
            self.smtp_username = settings.get('platform_email') or settings.get('platform_email_smtp_username') or settings.get('smtp_username') or ''
            self.smtp_password = settings.get('platform_email_password') or settings.get('platform_email_smtp_password') or settings.get('smtp_password') or ''
            self.from_email = settings.get('platform_email') or settings.get('platform_email_from') or settings.get('smtp_from_email') or 'noreply@gigsfill.com'
            # 2026-11-15: transport-aware. This path sends through
            # email_service._smtp_send (or EmailService), which uses the Zoho
            # Mail HTTPS API and never reads this password -- so requiring one
            # here meant a blank `platform_email_password`, the correct
            # production state, skipped the send silently. Copies 13-19 of the
            # trap at email_service.py:429, in its POSITIVE form, which the
            # sweep for `if not ...pass` did not match.
            self.enabled = bool(self.smtp_server and self.smtp_username
                            and (self.smtp_password or not _needs_pw()))
            # The admin master switch, checked HERE so every sender gets
            # it: this is the one gate they all share. See
            # texting_enabled() for why it was not enough to hide the UI.
            if self.enabled and not texting_enabled(db):
                logger.info("[SMS] platform texting is switched off "
                            "(Platform Settings -> Text Settings); no "
                            "messages will be sent")
                self.enabled = False
        except Exception:
            pass

    @staticmethod
    def normalize_phone(phone: str) -> Optional[str]:
        """Strip phone to digits only, return 10-digit US number or None"""
        if not phone:
            return None
        digits = re.sub(r'\D', '', phone)
        # Handle 1+10 digit (US country code)
        if len(digits) == 11 and digits.startswith('1'):
            digits = digits[1:]
        return digits if len(digits) == 10 else None

    def user_has_sms_enabled(self, user_id: int, notification_type: str) -> bool:
        """Check if user has SMS enabled for this notification type"""
        from sqlalchemy import text as sa_text
        try:
            result = self.db.execute(
                sa_text("SELECT enabled FROM sms_preferences WHERE user_id = :uid AND notification_type = :type"),
                {"uid": user_id, "type": notification_type}
            ).scalar()
        except Exception:
            # Table doesn't exist yet
            return False
        # Default to False (opt-in) - user must explicitly enable SMS
        if result is None:
            return False
        return bool(result)

    def send_sms(self, user_id: int, phone: str, carrier: str,
                 notification_type: str, variables: Dict[str, str],
                 pref_type: Optional[str] = None) -> bool:
        """Send SMS to a user via carrier email gateway.

        `pref_type` separates *which template to render* from *which
        preference governs it*, defaulting to the same key. The ACH emails
        already work this way -- `venue_ach_processing` is gated on the
        venue's `venue_payment_charged` preference -- because the profile
        UI offers one toggle per concept, not one per template. Without
        this a text could only ever reach a user who had an
        `sms_preferences` row for a key the UI never shows, i.e. nobody.
        """
        if not self.enabled:
            return False

        # Check user preference
        if not self.user_has_sms_enabled(user_id, pref_type or notification_type):
            return False

        # Validate phone
        clean_phone = self.normalize_phone(phone)
        if not clean_phone:
            return False

        # Get gateway domain
        gateway = CARRIER_GATEWAYS.get(carrier)
        if not gateway:
            logger.info(f"Unknown carrier: {carrier}")
            return False

        # A gateway that no longer exists. Attempting it sends a message that
        # cannot arrive and returns a bounce to our own From address, so this
        # is a refusal rather than a failure -- and it is logged loudly,
        # because silence here is what let it run for days.
        if gateway in DEAD_GATEWAYS:
            logger.warning(
                "[SMS] %s is not reachable by email-to-text any more "
                "(%s); skipping %s for user %s. %s",
                CARRIER_NAMES.get(carrier, carrier), gateway,
                notification_type, user_id, DEAD_GATEWAYS[gateway])
            return False

        # Get message template
        template = SMS_TEMPLATES.get(notification_type)
        if not template:
            return False

        # Render message
        message = template
        for key, value in variables.items():
            message = message.replace('{' + key + '}', str(value or ''))

        # Truncate to 160 chars
        if len(message) > 160:
            message = message[:157] + '...'

        # Build email-to-SMS address
        sms_email = f"{clean_phone}@{gateway}"

        try:
            msg = MIMEText(message, 'plain')
            msg['From'] = self.from_email
            msg['To'] = sms_email
            # No subject for SMS - some carriers show it, keep it empty
            msg['Subject'] = ''

            logger.info(f"Sending to {sms_email} via {self.smtp_server}:{self.smtp_port}")

            # Shared transport — see email_service._smtp_send. Production
            # goes over the Zoho Mail HTTPS API because DO blocks outbound
            # SMTP. This message is plain text (carrier gateways choke on
            # HTML), which the transport detects and sends as plaintext.
            from backend.email_service import _smtp_send
            _smtp_send(self.smtp_server, self.smtp_port,
                       self.smtp_username, self.smtp_password, msg)

            logger.info(f"SMS sent to {sms_email}")
            return True

        except Exception as e:
            logger.error(f"Error sending to {sms_email}: {e}")
            return False


def notify_entity(db, entity_type, entity_id, notification_type, variables,
                  pref_type=None):
    """Best-effort SMS to every user on a venue or artist.

    The parallel of `EmailService._dispatch_sms`, for the senders that do
    NOT go through EmailService. `payout_scheduler` is the one that
    mattered: it sends the settlement emails over its own transport
    (`_send_html_email`), and EmailService was the only place
    `_dispatch_sms` was ever called from -- so `venue_payment_charged`
    and `artist_payment_sent`, both offered with a Text toggle in the
    profile UI since SMS shipped, had no sender at all. Ticking that box
    bought a text that could never arrive (2026-11-18).

    `pref_type` names the preference that governs this send when it is not
    the template's own key -- see `send_sms`.

    `variables` must be PLAIN text. The email paths pre-escape their
    values with `html.escape()`, and an SMS is not HTML: a venue called
    "Rock & Roll" would text as "Rock &amp; Roll".

    Fans out to the owner AND secondary entity users, like
    `_get_entity_emails` does -- a venue's team member who set up texting
    asked to be told. Each user's own `sms_preferences` row still decides
    (default off), inside `send_sms`.

    Returns the number of messages accepted by the transport. Never
    raises: the email has already gone out by the time this is called,
    and SMS is strictly an add-on.
    """
    if notification_type not in SMS_TEMPLATES:
        return 0
    sent = 0
    try:
        from backend.utils import get_all_entity_users
        svc = SmsService(db)
        if not svc.enabled:
            return 0
        for u in get_all_entity_users(db, entity_type, entity_id):
            if not u.get("phone") or not u.get("sms_carrier"):
                continue
            try:
                if svc.send_sms(user_id=u["user_id"], phone=u["phone"],
                                carrier=u["sms_carrier"],
                                notification_type=notification_type,
                                variables=variables,
                                pref_type=pref_type):
                    sent += 1
            except Exception as e:
                logger.error("[SMS] %s to user %s failed: %s",
                             notification_type, u.get("user_id"), e)
    except Exception as e:
        logger.error("[SMS] fan-out for %s %s (%s) failed: %s",
                     entity_type, entity_id, notification_type, e)
    return sent


def sms_short_date(date_val):
    """'Nov 15' -- the date form for a 160-character message.

    `format_email_date` gives "Saturday, November 15, 2026", which eats a
    third of an SMS and then gets truncated mid-sentence.
    """
    try:
        from datetime import datetime as _dt
        if isinstance(date_val, str):
            d = _dt.strptime(str(date_val)[:10], "%Y-%m-%d")
        else:
            d = _dt.combine(date_val, _dt.min.time())
        return d.strftime("%b %-d")
    except Exception:
        return str(date_val or "")
