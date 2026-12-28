"""
GigsFill Background Scheduler
==============================
Processes automated gig email notifications.
Runs in a background thread, checks every hour for emails that need to be sent.
"""

import threading
import logging
import time
import sqlite3
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from pathlib import Path
from backend.services.notification_service import format_time_12hr
from backend.services.email_dispatch import format_email_date
from backend.email_service import BLAST_OFF_DEFAULTS
from backend.services.gig_visibility import published_sql as _gv_pub
# 2026-11-21: and the same shape of rule for how a venue fills its dates.
# A sweep that mails "this gig is still open -- book it now" has no
# business at a venue whose artists cannot book. See `booking_mode`.
from backend.services.booking_mode import not_venue_books_sql as _bm_not_vb
logger = logging.getLogger("gigsfill.scheduler")

DB_PATH = Path(__file__).parent.parent / "backend.db"


APPROVAL_REMINDER_WEEKLY_DAYS = 7.0


def approval_reminder_decision(hours_until_gig, tier_sent, created_at,
                               last_weekly_at, now_utc):
    """Decide which venue-approval reminder (if any) is due right now.

    Returns `(fire_tier, fire_weekly)`. `fire_tier` is 0 (none) or the
    countdown tier 1/2/3 meaning 3-day / 2-day / 1-day. `fire_weekly` is
    a bool. At most one of the two is ever truthy.

    Two cadences:
      - Inside 72h, the countdown ladder fires once per tier, tracked by
        `reminder_tier_sent`. Windows are inclusive at the upper edge, so
        a request landing exactly at 72h enters the 3-day window at once.
      - Outside 72h, a weekly nudge fires so a request made far out
        doesn't go silent for weeks. Without this, a booking requested
        three weeks ahead got one email and then nothing for ~18 days.

    `created_at` and `last_weekly_at` are stored naive-UTC, so `now_utc`
    must also be naive-UTC — passing venue-local time here would skew the
    7-day threshold by the venue's offset. Unparseable timestamps
    suppress the weekly nudge rather than firing it every tick.
    """
    tier_sent = int(tier_sent or 0)

    if hours_until_gig <= 24:
        fire_tier = 3
    elif hours_until_gig <= 48:
        fire_tier = 2
    elif hours_until_gig <= 72:
        fire_tier = 1
    else:
        fire_tier = 0

    if fire_tier:
        # Already nagged at this tier or a more urgent one.
        return (0, False) if fire_tier <= tier_sent else (fire_tier, False)

    baseline_raw = last_weekly_at or created_at
    if not baseline_raw:
        return (0, False)
    try:
        baseline = datetime.fromisoformat(
            str(baseline_raw).replace("Z", "").strip()[:19]
        )
    except Exception:
        return (0, False)

    days_since = (now_utc - baseline).total_seconds() / 86400.0
    return (0, days_since >= APPROVAL_REMINDER_WEEKLY_DAYS)


def _raw_db_conn():
    """Return a raw DB connection with dict-style rows. Delegates to
    `backend.db.get_db_connection` so Postgres uses `_PgCompatConn` with
    a RealDictCursor + `?`→`%s` translation. Jul 1 2026 Postgres R1 fix."""
    from backend.db import get_db_connection
    return get_db_connection()


def _build_venue_detail_vars(cursor, venue_id, gig_notes=None):
    """Fetch venue details from SQLite cursor and return human-readable template variables."""
    try:
        cursor.execute("""
            SELECT venue_size,
                   address_line_1, address_line_2, city, state, postal_code,
                   has_stage, stage_width_ft, stage_depth_ft, setup_location_description,
                   has_sound_equipment, sound_equipment_description,
                   has_sound_engineer, sound_engineer_details,
                   has_lighting, lighting_description,
                   arrival_time_type, arrival_no_earlier_than_hour, arrival_no_earlier_than_period,
                   bar_tab_details, food_tab_details
            FROM venues WHERE id = ?
        """, (venue_id,))
        row = cursor.fetchone()
        if not row:
            return {}
        cols = ['venue_size','address_line_1','address_line_2','city','state','postal_code',
                'has_stage','stage_width_ft','stage_depth_ft','setup_location_description',
                'has_sound_equipment','sound_equipment_description','has_sound_engineer','sound_engineer_details',
                'has_lighting','lighting_description','arrival_time_type','arrival_no_earlier_than_hour',
                'arrival_no_earlier_than_period','bar_tab_details','food_tab_details']
        v = dict(zip(cols, row))

        # Address
        parts = []
        if v.get('address_line_1'): parts.append(v['address_line_1'])
        if v.get('address_line_2'): parts.append(v['address_line_2'])
        city_state_zip = ' '.join(filter(None, [v.get('city'), v.get('state'), v.get('postal_code')]))
        if city_state_zip: parts.append(city_state_zip)
        venue_address = ', '.join(parts) if parts else 'Not provided'

        # Capacity
        venue_capacity = v.get('venue_size') or 'Not specified'

        # Arrival
        atype = (v.get('arrival_time_type') or '').lower().strip()
        if atype == 'flexible':
            arrival_info = 'Flexible'
        elif atype == 'no_earlier_than' and v.get('arrival_no_earlier_than_hour'):
            h = int(v['arrival_no_earlier_than_hour'])
            period = (v.get('arrival_no_earlier_than_period') or 'PM').upper()
            arrival_info = f'No earlier than {h}:00 {period}'
        elif atype == 'no_earlier_than':
            # Type set but hour not filled in
            arrival_info = 'No earlier than — time not specified'
        else:
            # Not set at all — treat as flexible
            arrival_info = 'Flexible'

        # Stage
        if v.get('has_stage'):
            w, d = v.get('stage_width_ft'), v.get('stage_depth_ft')
            stage_info = f'Yes — {w}ft x {d}ft' if w and d else ('Yes — ' + v['setup_location_description']) if v.get('setup_location_description') else 'Yes'
        else:
            desc = v.get('setup_location_description') or ''
            stage_info = f'No — {desc}' if desc else 'No'

        # Sound
        if v.get('has_sound_equipment'):
            desc = v.get('sound_equipment_description') or ''
            sound_info = f'Provided — {desc}' if desc else 'Provided'
        else:
            sound_info = 'No — bring your own'

        # Engineer
        if v.get('has_sound_engineer'):
            details = v.get('sound_engineer_details') or ''
            engineer_info = f'Provided — {details}' if details else 'Provided'
        else:
            engineer_info = 'No'

        # Lighting
        if v.get('has_lighting'):
            desc = v.get('lighting_description') or ''
            lighting_info = f'Provided — {desc}' if desc else 'Provided'
        else:
            lighting_info = 'No'

        from urllib.parse import quote
        maps_url = f"https://www.google.com/maps/search/?api=1&query={quote(venue_address)}" if venue_address and venue_address != 'Not provided' else ''
        venue_address_link = f'<a href="{maps_url}" target="_blank" style="color: #8b5cf6; text-decoration: none;">{venue_address}</a>' if maps_url else venue_address

        return {
            'venue_address':      venue_address,
            'venue_address_link': venue_address_link,
            'venue_capacity':  venue_capacity,
            'arrival_info':    arrival_info,
            'stage_info':      stage_info,
            'sound_info':      sound_info,
            'engineer_info':   engineer_info,
            'lighting_info':   lighting_info,
            'bar_tab':         v.get('bar_tab_details') or 'None',
            'food_tab':        v.get('food_tab_details') or 'None',
            'notes_to_artist': gig_notes or '',
        }
    except Exception as e:
        logger.warning(f"Could not fetch venue details for {venue_id}: {e}")
        return {}

# Map notification_key -> email template_key
TEMPLATE_MAP = {
    'gig_confirmation': 'venue_gig_confirmation_reminder',
    'open_gig_4w':      'venue_open_gig_4w',
    'open_gig_2w':      'venue_open_gig_2w',
    'open_gig_1w':      'venue_open_gig_1w',
    'open_gig_36h':     'venue_open_gig_36h',
    'cancelled_blast':  'cancelled_gig_preferred_blast',
    'radius_blast':     'cancelled_gig_radius_blast',
}


def get_smtp_settings(cursor):
    """Load SMTP settings from platform_settings (DBAPI cursor)."""
    cursor.execute(
        "SELECT setting_key, setting_value FROM platform_settings "
        "WHERE setting_key LIKE '%smtp%' OR setting_key LIKE '%email%'"
    )
    return smtp_config_from_settings({row[0]: row[1] for row in cursor.fetchall()})


def smtp_config_from_settings(settings):
    """Build the config send_email expects from a platform_settings dict.

    Split out of get_smtp_settings so callers holding a SQLAlchemy session
    rather than a DBAPI cursor can reach the same logic instead of keeping
    a second copy of it that drifts.
    """
    smtp_config = {
        'server': 'smtp.gmail.com',
        'port': 587,
        'username': '',
        'password': '',
        'from_email': 'noreply@gigsfill.com',
    }

    smtp_config['username'] = (
        settings.get('platform_email') or settings.get('smtp_email') or ''
    )
    smtp_config['from_email'] = smtp_config['username'] or 'noreply@gigsfill.com'
    smtp_config['from_name'] = settings.get('platform_email_from_name') or ''
    smtp_config['password'] = (
        settings.get('platform_email_password') or settings.get('smtp_password') or ''
    )
    if settings.get('platform_smtp_server') or settings.get('smtp_server'):
        smtp_config['server'] = settings.get('platform_smtp_server') or settings.get('smtp_server')
    if settings.get('platform_smtp_port') or settings.get('smtp_port'):
        smtp_config['port'] = int(settings.get('platform_smtp_port') or settings.get('smtp_port'))

    return smtp_config


def get_template(cursor, template_key):
    """Get email template by key, or None when there is no such template.

    `template_key` is the only key column. There used to be a second
    lookup here on `notification_type`, "for DB compatibility" -- and
    production's `email_templates` has no such column, so that query could
    only ever raise `no such column`. It was unreachable while the template
    existed (the first lookup answers) and turned the ONE case it was
    written for -- a key with no row -- from a clean None into an
    exception, which is the opposite of a fallback. The caller's
    "template not found, run the populate script" branch could not run.

    The fixture hid it: `tests/conftest.py` declared `notification_type` on
    this table until 2026-12-18, so the query succeeded in every test and
    nowhere else.
    """
    cursor.execute(
        "SELECT subject, body FROM email_templates WHERE template_key = ? LIMIT 1",
        (template_key,)
    )
    row = cursor.fetchone()
    if row:
        return {'subject': row[0], 'body': row[1]}
    return None


"""The blast loop's emails interpolate user-controlled fields -- artist_name,
venue_name, gig_title, cancellation_reason. Without html.escape() a venue
named `<a href="http://phish.example/">click</a> Bar` would render as a live
phishing link in every nearby artist's blast email. Pre-built HTML the
dispatch path assembles (slots_html, venue_address_link, far_notice_*, ...)
must NOT be re-escaped or recipients see literal markup.
"""
# The allowlist itself lives in `backend/email_html_safe.py`, shared by all
# four renderers. This module kept its own copy with a "keep in sync"
# comment, and the copies drifted three times -- see that module.
from backend.email_html_safe import (
    HTML_SAFE_KEYS as _SCHED_HTML_SAFE_KEYS,
    is_safe_key as _sched_is_safe_key,
)


def render_template(template_str, variables):
    """Replace {{variable}} placeholders. Supports {{#var}}...{{/var}} conditional blocks.
    HTML-escapes every value EXCEPT keys in _SCHED_HTML_SAFE_KEYS."""
    import re
    import html as _html
    result = template_str
    def _replace_block(m):
        key = m.group(1)
        inner = m.group(2)
        return inner if variables.get(key) else ''
    result = re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _replace_block, result, flags=re.DOTALL)
    # A TBD value eats the "$" its template wrote (2026-11-20). One
    # definition, in email_service, because this module and
    # payout_scheduler each have their own renderer and a sender taught to
    # answer TBD in either would otherwise have mailed "$TBD".
    try:
        from backend.email_service import strip_dollar_before_tbd as _sdbt
        result = _sdbt(result, variables)
    except Exception:          # pragma: no cover - import cycle safety
        pass
    for key, value in variables.items():
        raw = str(value or '')
        # `is_safe_key`, not bare set membership: the shared module's
        # HTML_SAFE_SUFFIXES (`_html` / `_url` / `_href`) are half the rule
        # and all three escaping renderers were ignoring them (2026-12-01),
        # so 26 composed template variables were being escaped and five
        # emails shipped literal markup -- the admin message pair's
        # `body_html` and `history_html`, the multi-date blast's
        # `gigs_list_html` and the series hold offer's `rows_html`.
        rendered = raw if _sched_is_safe_key(key) else _html.escape(raw, quote=False)
        result = result.replace(f"{{{{{key}}}}}", rendered)
    return result


def send_email(smtp_config, to_email, subject, body_html,
               unsub_user_id=None, unsub_type=None, reply_to=None,
               template_key=None):
    """Send a single email.

    `unsub_user_id` + `unsub_type` add the RFC 8058 one-click unsubscribe
    header and a visible footer link. They are optional because this
    function also carries operational mail nobody can opt out of, but any
    bulk notification MUST pass them: Gmail and Yahoo have required a
    working unsubscribe from bulk senders since Feb 2024, and the penalty
    lands on the sending domain — which is the same domain that carries
    contracts and payout notices.

    `reply_to` points replies somewhere other than the sending address.
    Used by an artist's own blast: a fan hitting reply should reach the
    band, not booking@gigsfill.com, where nobody would know what the
    message was about.
    """
    from backend.email_service import transport_needs_password
    if not smtp_config['username'] or (transport_needs_password()
                                       and not smtp_config['password']):
        return False

    try:
        msg = MIMEMultipart('alternative')
        _fn = smtp_config.get('from_name', '')
        if _fn:
            from email.utils import formataddr as _fa
            msg['From'] = _fa((_fn, smtp_config['from_email']))
        else:
            msg['From'] = smtp_config['from_email']
        msg['To'] = to_email
        msg['Subject'] = subject
        if reply_to:
            msg['Reply-To'] = reply_to
        if unsub_user_id and unsub_type:
            from backend.email_service import decorate_unsubscribe
            body_html = decorate_unsubscribe(
                msg, body_html, unsub_user_id, unsub_type,
                smtp_config['from_email'])
        msg.attach(MIMEText(body_html, 'html'))

        # Shared transport. In production this goes out over the Zoho Mail
        # HTTPS API because DigitalOcean blocks outbound SMTP from this
        # droplet; _smtp_send keeps the real SMTP paths (465 SSL / 587
        # STARTTLS / plain) for environments that can reach a mail server.
        from backend.email_service import _smtp_send
        # `template_key` is what the admin Email Log filters on. Messages
        # built here are hand-assembled rather than rendered from a
        # template row, so without a label they all land in the log as
        # "—" and a showcase blast cannot be told from a digest.
        _smtp_send(smtp_config['server'], smtp_config['port'],
                   smtp_config['username'], smtp_config['password'], msg,
                   template_key=template_key, user_id=unsub_user_id)
        return True
    except Exception as e:
        logger.error(f"Email send failed to {to_email}: {e}")
        return False


def get_platform_timezone():
    """Read platform timezone from DB; fall back to America/Los_Angeles."""
    from zoneinfo import ZoneInfo
    try:
        conn = _raw_db_conn()
        row = conn.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'platform_timezone'"
        ).fetchone()
        conn.close()
        if row and row[0]:
            return ZoneInfo(row[0])
    except Exception as e:
        logger.warning(f"Could not read platform_timezone: {e}")
    return ZoneInfo("America/Los_Angeles")


def compute_target_date(time_value, time_unit):
    """Compute the gig date we should be targeting today based on the lead time.
    Uses platform local time so a gig on Friday reads as Friday even after 4 PM UTC.
    For 'hours', returns the date of the datetime that is time_value hours from now."""
    tz = get_platform_timezone()
    now_local = datetime.now(tz)
    if time_unit == 'weeks':
        return now_local.date() + timedelta(weeks=time_value)
    elif time_unit == 'hours':
        return (now_local + timedelta(hours=time_value)).date()
    else:
        return now_local.date() + timedelta(days=time_value)


def compute_target_datetime(time_value, time_unit):
    """For hour-based blasts: return the exact window (start, end) to match gig start times."""
    tz = get_platform_timezone()
    now_local = datetime.now(tz)
    if time_unit == 'hours':
        target = now_local + timedelta(hours=time_value)
        return target, target + timedelta(hours=1)
    elif time_unit == 'weeks':
        target_date = now_local.date() + timedelta(weeks=time_value)
        return None, None  # date-based, not window-based
    else:
        target_date = now_local.date() + timedelta(days=time_value)
        return None, None


def process_gig_confirmation(cursor, smtp_config):
    """Process gig confirmation reminders for booked gigs.

    Jul 2026: timing hard-wired to 1 week (was previously venue-configurable via
    venue_email_notifications.time_value/time_unit — the columns are now dormant).
    Rationale: artist-side surfaces standard cadence; venue drift created UX
    mismatch nobody used. Enable toggle is still honored per venue.
    """
    # Get all active venues — read enable flag; timing is hard-coded below.
    cursor.execute("""
        SELECT v.id as venue_id
        FROM venues v
        LEFT JOIN venue_email_notifications ven
            ON ven.venue_id = v.id AND ven.notification_key = 'gig_confirmation'
        WHERE COALESCE(ven.enabled, 1) = 1
          AND COALESCE(v.payment_status, 'active') != 'suspended'
    """)
    venue_settings = cursor.fetchall()

    template = get_template(cursor, 'venue_gig_confirmation_reminder')
    if not template:
        return

    # Hard-wired: 1 week before the gig.
    time_value, time_unit = 1, 'weeks'
    for (venue_id,) in venue_settings:
        target_date = compute_target_date(time_value, time_unit)
        target_date_str = target_date.strftime('%Y-%m-%d')

        # Find booked gigs on the target date that haven't had this email sent.
        # FIX (May 2026): Dedup is now strictly by (gig_id, notification_key).
        # Previously the SELECT also keyed on sent_for_date, intending to allow
        # re-send if a venue changed their timing setting — but the
        # gig_email_log UNIQUE constraint is (gig_id, notification_key) only,
        # so the INSERT would silently no-op while the email kept sending,
        # causing hourly spam. Once a confirmation has been sent for a gig,
        # it is never re-sent — even if the venue changes their lead time.
        # The sent_for_date column is kept in the schema for informational
        # purposes but is no longer part of dedup.
        # Jul 2026 refactor: dropped the legacy single-slot UNION leg
        # (`WHERE g.artist_id IS NOT NULL`). Every gig now has a
        # gig_slots row post-backfill (see db.setup_database), and
        # `gigs.artist_id` was a duplicate of `gig_slots.artist_id`
        # for single-slot gigs. Slot-only path handles both shapes.
        # Jul 2026 bug fix: read start/end from gs (per-artist slot), not g
        # (gig umbrella). For a multi-slot gig where the artist's actual set
        # is e.g. 8-10pm within a 7-11pm gig, the confirmation reminder was
        # showing the umbrella window instead of the artist's slot window.
        # 2026-08-08 audit fix (finding #13): two bugs here.
        # (1) Outer `AND g.status = 'booked'` dropped every partial
        # multi-slot gig — parent gigs.status stays 'open' until the
        # last slot books (see routes/gigs.py:2853-2862), so any artist
        # on slot 1 of a 3-slot gig never got the T-1w reminder.
        # (2) The exclusion `g.id NOT IN (SELECT gig_id ... WHERE
        # notification_key='gig_confirmation')` was gig-scoped, so once
        # the FIRST artist on a multi-slot gig got a reminder, every
        # subsequent artist (booked later, or in later slots) was
        # silently skipped. Fix: scope the exclusion per artist by
        # extending the notification_key with the artist id
        # ('gig_confirmation_a{aid}') — the UNIQUE(gig_id,
        # notification_key) constraint on gig_email_log still holds
        # because keys are per-artist-distinct. Drop the outer
        # g.status filter — the JOIN's gs.status='booked' already
        # restricts to slots that actually got booked.
        cursor.execute("""
            SELECT g.id, g.date, gs.start_time, gs.end_time,
                   gs.pay as pay, g.notes, gs.artist_id, gs.booked_lineup,
                   v.venue_name as venue_name
            FROM gigs g
            JOIN venues v ON v.id = g.venue_id
            JOIN gig_slots gs ON gs.gig_id = g.id AND gs.status = 'booked'
            WHERE g.venue_id = ?
              AND g.date = ?
              AND gs.artist_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM gig_email_log el
                  WHERE el.gig_id = g.id
                    AND (
                        -- New per-artist key (post-2026-08-08).
                        el.notification_key = 'gig_confirmation_a' || gs.artist_id
                        -- Backward-compat: gigs that already got the OLD
                        -- shared 'gig_confirmation' key before the deploy
                        -- shouldn't send a duplicate to every artist on
                        -- the next cron fire. Treat the old marker as
                        -- "everyone on this gig was already notified".
                        OR el.notification_key = 'gig_confirmation'
                    )
              )
        """, (venue_id, target_date_str))

        gigs = cursor.fetchall()

        for gig in gigs:
            (gig_id, date, start_time, end_time, pay, gig_notes, artist_id,
             booked_lineup, venue_name) = gig

            # Every user on the artist, not just the owner (2026-10-09). Any
            # member may be the one actually playing, and each has their own
            # email_preferences row, so the right default is that everyone sees
            # it and silences it individually.
            cursor.execute("SELECT a.name FROM artists a WHERE a.id = ?", (artist_id,))
            _a = cursor.fetchone()
            if not _a:
                continue
            artist_name = _a[0]

            cursor.execute("""
                SELECT u.id, u.email FROM users u
                WHERE u.email IS NOT NULL AND TRIM(u.email) != '' AND u.id IN (
                    SELECT user_id FROM artists WHERE id = ? AND user_id IS NOT NULL
                    UNION
                    SELECT user_id FROM entity_users
                    WHERE entity_type = 'artist' AND entity_id = ?
                )
            """, (artist_id, artist_id))
            _recipients = cursor.fetchall()
            if not _recipients:
                continue

            venue_vars = _build_venue_detail_vars(cursor, venue_id, gig_notes=gig_notes)
            # BUG FIX (Jul 2026 audit): format pay to two decimals matching
            # every other pay-rendering site (e.g., f'{float(pay):,.2f}' in
            # send_booking_emails). Previously rendered as the raw column
            # value → "$100" for integer rows, "$100.5" for .5 amounts,
            # "$100.00" only when it happened to have two decimals in DB.
            try:
                _pay_str = f"{float(pay or 0):,.2f}"
            except (TypeError, ValueError):
                _pay_str = pay or '0.00'
            variables = {
                'artist_name': artist_name,
                'venue_name': venue_name,
                'artist_id': str(artist_id),
                'venue_id': str(venue_id),
                'date': format_email_date(date),
                'start_time': format_time_12hr(start_time),
                'end_time': format_time_12hr(end_time),
                'pay': _pay_str,
                # The lineup they booked. The template has had a Lineup row
                # gated on this variable all along and the variable was never
                # supplied, so the row never rendered. On a gig priced per
                # lineup this is the one line that says what to turn up with.
                'band_formats': (booked_lineup or '').strip(),
                **venue_vars,
            }

            subject = render_template(template['subject'], variables)
            body = render_template(template['body'], variables)

            # Per recipient, so one member opting out does not silence the
            # rest — the preference is read from each user's own row.
            _sent_any = False
            for _uid, _uemail in _recipients:
                cursor.execute("""
                    SELECT enabled FROM email_preferences
                    WHERE user_id = ? AND notification_type = 'venue_gig_confirmation_reminder'
                """, (_uid,))
                _p = cursor.fetchone()
                if _p and _p[0] == 0:
                    continue
                if send_email(smtp_config, _uemail, subject, body,
                              template_key='venue_gig_confirmation_reminder'):
                    _sent_any = True
            if _sent_any:
                # 2026-08-08 audit fix (finding #13): key on per-artist
                # notification_key so the SELECT above correctly excludes
                # only THIS artist's already-sent reminder for THIS gig.
                # The old shared 'gig_confirmation' key meant that once
                # artist A on a multi-slot gig got their reminder, artist
                # B never did. Per-artist keys are stable across restarts
                # and don't require schema changes.
                cursor.execute("""
                    INSERT INTO gig_email_log (gig_id, venue_id, notification_key, sent_for_date, recipient_count)
                    VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT(gig_id, notification_key) DO UPDATE SET
                        recipient_count = recipient_count + 1
                """, (gig_id, venue_id, f"gig_confirmation_a{artist_id}", target_date_str))
                # Let go of the write lock before the NEXT gig in this loop
                # sends. `send_email` logs through `_log_email`'s own
                # short-lived session -- deliberately separate, so a caller
                # that rolls back cannot erase the record of mail already
                # sent -- which is therefore exactly what deadlocks against
                # this still-open write. `_run` commits only once the whole
                # job returns, so without this the dedup row for gig N was
                # held across every send for gig N+1, and each of those
                # burned the full busy_timeout (10s, db.py:83) and lost its
                # email_log row. Same bug as the availability sweep, found
                # in the journal at 2026-12-07 20:57 and fixed in
                # services/availability_reminder.py; this copy is latent
                # rather than observed, because it needs two gigs drawing
                # confirmations in one tick.
                #
                # Committing per gig is also the right idempotency
                # boundary: this row is what stops the reminder re-sending
                # hourly, so losing it to a rollback later in the loop
                # would spam a venue about mail already delivered.
                _cgc = getattr(cursor, "connection", None)
                if _cgc is not None:
                    try:
                        _cgc.commit()
                    except Exception as _cgc_err:
                        logger.warning(
                            "[SCHED] commit after gig_confirmation log failed "
                            "for gig %s artist %s: %s",
                            gig_id, artist_id, _cgc_err)


from backend.services import gig_pay as _gp


def _build_slots_html_for_scheduler(cursor, gig_id, gig_pay, gig_artist_type,
                                    gig_band_formats, gig_styles,
                                    artist_override_pay=None, gig_row=None,
                                    artist_row=None):
    """Build slots_html table rows for scheduler emails.

    May 2026 part 10d: matches the indentation hierarchy used by the
    new-gig blast (gigs.py:_build_gigs_html) — multi-slot gigs get a
    "Slot N" header indented one level, with the slot's fields indented
    another level beneath it. Single-slot gigs indent fields one level.

    artist_override_pay: if set (preferred artist with a per-artist pay
    override), display max(slot_pay, override) so the override wins for
    each slot. Mirrors gigs.py:_build_slots_html.
    """
    from backend.services.notification_service import format_time_12hr

    def _row(label, value, color="#111827", weight="500", indent=0):
        lpad = f"padding:6px 0 6px {indent}px;" if indent else "padding:6px 0;"
        lw = max(80, 130 - indent)
        return (f'<tr><td style="{lpad}font-size:14px;color:#6b7280;'
                f'width:{lw}px;vertical-align:top;">{label}</td>'
                f'<td style="padding:6px 0;font-size:14px;color:{color};'
                f'font-weight:{weight};vertical-align:top;">{value}</td></tr>')

    SEP = '<tr><td colspan="2" style="padding:4px 0;border-top:1px solid #e5e7eb;"></td></tr>'
    try:
        # Door-deal aware: pull deal_type / door_pct / guarantee_cents so the
        # rendered "Pay" row shows "$50 guarantee + 20% of door" for door
        # split slots instead of just the flat amount.
        slots = cursor.execute(
            "SELECT start_time, end_time, pay, artist_type, band_formats, styles, "
            # The four rungs go LAST: this row is read by position (s[2],
            # s[4], ...), so anything inserted mid-list silently shifts
            # every field after it.
            "deal_type, door_pct, guarantee_cents, "
            "pay_solo, pay_duo, pay_trio, pay_full_band "
            "FROM gig_slots WHERE gig_id=? AND status='open' ORDER BY start_time",
            (gig_id,)
        ).fetchall()
    except Exception:
        slots = []
    if not slots:
        return ''  # no slots, template will use start_time/pay/etc directly
    _multi = len(slots) > 1
    field_indent = 32 if _multi else 16
    html = ''
    from backend.services.email_dispatch import format_pay_summary_with_sign as _fpay
    for i, s in enumerate(slots):
        if i > 0:
            html += SEP
        if _multi:
            html += ('<tr><td colspan="2" style="padding:8px 0 4px 16px;font-size:14px;'
                     f'color:#7c6bff;font-weight:700;">Slot {i + 1}</td></tr>')
        t_s = format_time_12hr(s[0] or '')
        t_e = format_time_12hr(s[1] or '')
        time_str = f"{t_s} – {t_e}" if t_e else t_s
        # Door-deal aware: when this slot is a door split, render the full
        # deal terms. Otherwise pick the override-aware flat amount.
        _slot_for_helper = {
            "pay": s[2], "deal_type": s[6], "door_pct": s[7], "guarantee_cents": s[8],
        }
        if (s[6] or "").lower() == "door":
            pay_display = _fpay(_slot_for_helper, fallback_pay=gig_pay)
        else:
            # `first_stated`, not `a or b or 0` (2026-11-20). That chain
            # had two faults at once: the `or 0` printed "$0" for a night
            # nobody had priced, and a slot's real ZERO fell through to the
            # gig's figure -- so a charity slot on a $200 gig advertised
            # $200 in the blast.
            _stated = _gp.first_stated(s[2], gig_pay)
            if _stated is None:
                pay_display = _gp.PAY_TBD
            else:
                base_pay = float(_stated)
                if artist_override_pay is not None:
                    try:
                        base_pay = max(base_pay, float(artist_override_pay))
                    except Exception:
                        pass
                pay_display = _gp.pay_text(base_pay)
        atype  = s[3] or gig_artist_type or ''
        lineup = ', '.join(x.strip() for x in (s[4] or gig_band_formats or '').split(',') if x.strip())
        # Per-lineup pricing: quote this recipient their own rung for this
        # slot and name only the lineups they can bring. Untouched where the
        # caller passes no gig_row, or where the gig has no ladder.
        if gig_row is not None:
            _q_pay, _q_lineups = _gp.quote_for_artist(
                gig_row, artist_row or {},
                slot_row={"pay": s[2], "artist_type": s[3],
                          "band_formats": s[4],
                          # This slot's own rungs, where it has any. Without
                          # them a headliner slot priced above its gig is
                          # blasted at the opener's figure.
                          "pay_solo": s[9], "pay_duo": s[10],
                          "pay_trio": s[11], "pay_full_band": s[12]},
                override_dollars=artist_override_pay)
            if _q_pay:
                pay_display = _q_pay
            if _q_lineups:
                lineup = ', '.join(_q_lineups)
        st     = ', '.join(x.strip() for x in (s[5] or gig_styles or '').split(',') if x.strip())
        html += _row("Time", time_str, indent=field_indent)
        html += _row("Pay",  pay_display, color="#059669", weight="600", indent=field_indent)
        if atype:
            html += _row("Type",   atype,  indent=field_indent)
        if lineup:
            html += _row("Lineup", lineup, indent=field_indent)
        if st:
            html += _row("Styles", st,     indent=field_indent)
    return html


def process_open_gig_notifications(cursor, smtp_config, notification_key):
    # Feature flag — when true (default), this function ENQUEUES per
    # artist into artist_email_digest_queue instead of sending one
    # email per gig per artist. The morning digest job
    # send_daily_artist_digest then bundles all queued items into a
    # single per-artist email at 9 AM (artist-local). Set
    # open_gig_daily_digest_enabled='false' in platform_settings to
    # revert to the legacy per-gig per-window send path below.
    try:
        _flag = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key='open_gig_daily_digest_enabled'"
        ).fetchone()
        _digest_mode = bool(_flag and (_flag[0] or "").strip().lower() in ("true", "1"))
    except Exception:
        _digest_mode = True  # safe default — bundle by default if flag missing

    # 2026-08-24: force immediate-send for open_gig_36h regardless of digest
    # mode. The daily digest fires at 6 AM artist-local — useless for a gig
    # that's happening within 36h (e.g. tonight). Same-day windows must
    # hit inboxes now, not tomorrow morning after the show is done.
    if notification_key == 'open_gig_36h':
        _digest_mode = False
    """Process open gig notifications — email all preferred artists"""
    logger.info(f"[SCHED] process_open_gig_notifications: {notification_key}")
    template_key = TEMPLATE_MAP.get(notification_key)
    if not template_key:
        logger.warning(f"[SCHED] No template_key for {notification_key}")
        return

    # Jul 2026: intervals hard-wired per key (was venue-configurable, columns
    # now dormant). Enable toggle + blast_all_* still honored per venue.
    hard_wired = {'open_gig_4w': (4, 'weeks'), 'open_gig_2w': (2, 'weeks'), 'open_gig_1w': (1, 'weeks'), 'open_gig_36h': (36, 'hours')}
    time_value, time_unit = hard_wired.get(notification_key, (1, 'weeks'))

    # Jul 2026: per-key waive_frequency default when the venue has no row —
    # 4w/2w do NOT waive frequency limits by default; 1w/36h do. This matches
    # the venue-user spec (early reminders informational, late reminders push
    # to fill). Venues that touched the setting override the default via
    # ven.waive_frequency; the COALESCE parameter is the fallback for NULL.
    waive_freq_default = {'open_gig_4w': 0, 'open_gig_2w': 0, 'open_gig_1w': 1, 'open_gig_36h': 1}.get(notification_key, 1)

    # Get all active venues — read enable flag + blast_all_* + waive_frequency only.
    cursor.execute("""
        SELECT v.id as venue_id,
               COALESCE(ven.blast_all_enabled, 0) as blast_all_enabled,
               COALESCE(ven.blast_all_radius, 20) as blast_all_radius,
               COALESCE(ven.waive_frequency, ?) as waive_frequency
        FROM venues v
        LEFT JOIN venue_email_notifications ven
            ON ven.venue_id = v.id AND ven.notification_key = ?
        WHERE COALESCE(ven.enabled, 1) = 1
          AND COALESCE(v.payment_status, 'active') != 'suspended'
          -- 2026-11-21: and not a venue that books its own line-up. The
          -- email says "still open -- book it now"; there, nobody can.
          -- Gated on the VENUE, which takes the daily digest with it:
          -- this function is the only thing that enqueues an open gig
          -- into artist_email_digest_queue, so one clause covers both
          -- the per-gig send and the 6am bundle.
          AND """ + _bm_not_vb("v") + """
    """, (waive_freq_default, notification_key))
    venue_settings = cursor.fetchall()

    template = get_template(cursor, template_key)
    if not template:
        return

    import math as _math
    tz = get_platform_timezone()
    now_tz = datetime.now(tz)

    for venue_row in venue_settings:
        venue_id       = venue_row[0]
        blast_all_en   = bool(venue_row[1])
        blast_all_mi   = int(venue_row[2] or 20)
        waive_freq     = bool(venue_row[3])

        # Compute target date; for hours compute a time window
        target_date = compute_target_date(time_value, time_unit)
        target_date_str = target_date.strftime('%Y-%m-%d')

        # Find open gigs on target date not yet notified.
        # FIX (May 2026): dedup by (gig_id, notification_key) only — see comment in
        # process_gig_confirmation. Once an email has been sent for this gig+key,
        # it is never re-sent, even if the venue changes their lead time.
        cursor.execute("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.notes, g.artist_type,
                   g.title, g.band_formats, g.styles,
                   v.venue_name, v.city, v.state, v.latitude, v.longitude,
                   g.last_cancelled_artist_id,
                   -- Appended at the END deliberately: the row below is
                   -- unpacked positionally, so anything inserted mid-list
                   -- silently shifts every name after it.
                   g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band
            FROM gigs g
            -- A test venue never solicits real artists. `is_test` hid these venues from
            -- public gig search (routes/gigs.py:1503,1574) but nothing in the email
            -- layer honoured it, so demo gigs were blasted anyway — harmless only
            -- while the one artist in range was the admin's own band. Found
            -- 2026-10-14, before building venue mockups named after real
            -- businesses, which would have emailed those venues' own artists about
            -- gigs that do not exist. On the JOIN rather than the WHERE so it
            -- cannot be lost when a WHERE clause is next edited. TRANSACTIONAL mail
            -- (booking confirmations, reminders, review requests) is deliberately
            -- NOT filtered: if a gig does get booked, both sides must still hear.
            JOIN venues v ON v.id = g.venue_id AND COALESCE(v.is_test, 0) = 0
            -- 2026-11-23: and not a venue that has hidden itself.
            -- The switch's own copy promises no blast and no digest
            -- goes out about a hidden venue; this is that promise.
            -- Spelled out rather than imported because these sweeps
            -- run on a raw DBAPI connection with no bound params.
            AND COALESCE(v.is_live, 1) = 1
            WHERE g.venue_id = ?
              AND g.date = ?
              AND g.status = 'open'
              -- Jul 2026: dropped `AND (g.artist_id IS NULL OR g.artist_id = '')`
              -- guard. Pre-unification it excluded booked single-slot gigs; post-
              -- backfill `g.status='open'` already means "at least one slot open"
              -- (book_gig only flips gig-level status to 'booked' when the LAST
              -- slot books). Worse, multi-slot gigs can retain a stale gigs.artist_id
              -- from an older book_gig write while still having open slots — the
              -- guard was suppressing legitimate blasts on those partially-open
              -- gigs (verified against gig 539, 2 of 3 slots booked, stale artist_id=3).
              -- Skip held gigs (Hold feature, Jun 2026). The venue is
              -- privately offering to their preferred list; firing the
              -- 36h/1w/2w/4w blasts would defeat the whole point of the
              -- hold. Once the hold resolves to 'open' (via venue
              -- release or exhaustion → Open to All), hold_status is
              -- NULL again and blasts can fire normally.
              AND (g.hold_status IS NULL OR g.hold_status NOT IN ('active', 'exhausted'))
              -- And drafts (2026-11-20): an unpublished gig must not
              -- be blasted to anybody. Rule lives in
              -- services/gig_visibility.py.
              """ + _gv_pub("g") + """
              AND g.id NOT IN (
                  SELECT gig_id FROM gig_email_log
                  WHERE notification_key = ?
              )
        """, (venue_id, target_date_str, notification_key))

        gigs = cursor.fetchall()

        for gig in gigs:
            (gig_id, date, start_time, end_time, pay, gig_notes, artist_type,
             gig_title, band_formats, styles, venue_name, city, state, vlat,
             vlon, _last_cancelled,
             _pay_solo, _pay_duo, _pay_trio, _pay_full_band) = gig
            # The shape gig_pay works in, so the blast can quote each
            # recipient the rung THEY would be paid instead of the flat
            # figure. See gig_pay.quote_for_artist.
            _gig_row = {
                "id": gig_id, "pay": pay, "artist_type": artist_type,
                "band_formats": band_formats,
                "pay_solo": _pay_solo, "pay_duo": _pay_duo,
                "pay_trio": _pay_trio, "pay_full_band": _pay_full_band,
            }

            # For hours-based blasts, fire if gig is within the target window.
            # Window: from now+(hours-2) to now+(hours+2) — 4h total to handle
            # scheduler timing variance and missed runs.
            # Also fires as a catch-up if gig hasn't been notified yet and is still future.
            if time_unit == 'hours':
                try:
                    # Audit fix (May 2026 part 9): localize the gig's start
                    # time in the VENUE's timezone, not the platform tz. A
                    # venue 3h ahead/behind platform would otherwise have its
                    # "36h before" window fire 3h early or late.
                    try:
                        from backend.utils import get_venue_timezone_str as _gvtz
                        from backend.db import SessionLocal as _SL2
                        _vdb = _SL2()
                        try:
                            _vtz_str = _gvtz(_vdb, venue_id)
                        finally:
                            _vdb.close()
                        import pytz as _pytz_v
                        _venue_tz = _pytz_v.timezone(_vtz_str)
                    except Exception:
                        _venue_tz = tz
                    gig_dt_naive = datetime.strptime(f"{date} {(start_time or '00:00')[:5]}", "%Y-%m-%d %H:%M")
                    gig_dt = gig_dt_naive.replace(tzinfo=_venue_tz)
                    # Primary window: ±2h around target
                    window_start = now_tz + timedelta(hours=time_value - 2.0)
                    window_end   = now_tz + timedelta(hours=time_value + 2.0)
                    # Catch-up: also fire if gig is still in the future but missed the window
                    # (gig hasn't been notified, still open, gig start is at least 1h away)
                    in_catchup = (gig_dt > now_tz + timedelta(hours=1)) and (gig_dt <= now_tz + timedelta(hours=time_value + 2.0))
                    if not (window_start <= gig_dt <= window_end) and not in_catchup:
                        continue
                except Exception as _we:
                    continue

            # Jul 2026: frequency_exempt is now venue-gated per notification via
            # waive_frequency. When ON (default), the email lifts frequency limits
            # so preferred artists can book even inside their frequency window.
            # When OFF, we still fire the reminder email but limits stay in place.
            # 2026-08-24: when blast_all_en=1 for this window (venue has opened
            # the gig to non-preferred artists in radius), ALSO set
            # radius_blast_token so is_blast_open evaluates True and non-preferred
            # artists can actually book from the calendar / their email link.
            # Without this, the email said "open to all in radius" but the gig
            # modal still showed "Preferred Status Required" and blocked them.
            import secrets as _secrets_ogn
            blast_token = _secrets_ogn.token_urlsafe(32) if blast_all_en else ''
            if blast_all_en and waive_freq:
                cursor.execute(
                    "UPDATE gigs SET frequency_exempt = 1, radius_blast_token = ? WHERE id = ?",
                    (blast_token, gig_id)
                )
            elif blast_all_en:
                cursor.execute(
                    "UPDATE gigs SET radius_blast_token = ? WHERE id = ?",
                    (blast_token, gig_id)
                )
            elif waive_freq:
                cursor.execute(
                    "UPDATE gigs SET frequency_exempt = 1 WHERE id = ?",
                    (gig_id,)
                )
            venue_vars = _build_venue_detail_vars(cursor, venue_id, gig_notes=gig_notes)
            sent_count = 0

            # ── Always notify preferred artists ──
            # FIX (May 2026): exclude artists with a blackout date covering the gig date.
            # An artist who blocked May 6 should not get a blast for a May 6 gig.
            # The same filter is applied in the blast-all branch below and in radius_blast.
            #
            # FIX (Jul 2026, revised Jul 1 2026): filter by artist_type
            # correctly on multi-slot mixed-type gigs. The prior version
            # accepted (gig-level type match) OR (any open-slot type match)
            # — but the OR let a mixed gig with all Live Band slots BOOKED
            # and only a Comedian slot OPEN through to Live Band artists,
            # because gig-level artist_type was still "Live Band".
            #
            # Correct rule:
            #   - If the gig has slot rows AND at least one slot has an
            #     explicit artist_type set, require an OPEN slot whose
            #     type matches the artist. Fall back to the gig-level
            #     type when the slot's type is NULL/empty (inherit).
            #   - If the gig has no slot rows (or every slot's type is
            #     NULL/empty), fall back to gig-level type match — this
            #     is the single-slot / legacy path.
            cursor.execute("""
                SELECT a.id as artist_id, a.name, u.email, u.id as user_id,
                       a.artist_type, a.band_formats, a.styles,
                       COALESCE(a.has_own_equipment, 0) as has_own_equipment
                FROM preferred_artists pa
                JOIN artists a ON a.id = pa.artist_id
                JOIN users u ON u.id = a.user_id
                WHERE pa.venue_id = ? AND pa.status = 'approved'
                  AND a.id NOT IN (
                      SELECT artist_id FROM venue_artist_bans WHERE venue_id = ?
                  )
                  AND (? IS NULL OR a.id != ?)
                  -- 2026-10-05: see services/member_availability.py — skip only when
                  -- no member of the band is free that night.
                  AND NOT (
    EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _any_m
    )
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _free_m
        WHERE NOT EXISTS (
            SELECT 1 FROM member_days_off d
            WHERE d.user_id = _free_m.user_id
              AND (d.artist_id = 0 OR d.artist_id = a.id)
              AND date(d.day) = date(?)
        )
    )
                  )
                  AND (
                      -- Case A: at least one OPEN slot matches by type.
                      EXISTS (
                          SELECT 1 FROM gig_slots gs
                          WHERE gs.gig_id = ? AND gs.status = 'open'
                            AND LOWER(COALESCE(NULLIF(gs.artist_type, ''), ?)) = LOWER(a.artist_type)
                      )
                      -- Case B: legacy path — no open slot rows exist.
                      OR (
                          NOT EXISTS (
                              SELECT 1 FROM gig_slots gs2
                              WHERE gs2.gig_id = ? AND gs2.status = 'open'
                          )
                          AND ? IS NOT NULL
                          AND LOWER(a.artist_type) = LOWER(?)
                      )
                  )
            """, (venue_id, venue_id, _last_cancelled, _last_cancelled, str(date)[:10],
                  gig_id, artist_type, gig_id, artist_type, artist_type))
            _preferred_pretype = cursor.fetchall()
            # Jul 1 2026 fix: band_formats + styles overlap filter in
            # Python (SQL comma-list intersection is ugly). A Solo/Duo
            # Live Band artist should not receive blasts for Trio-only
            # slots. Pulls each open slot's band_formats/styles and
            # requires at least one open slot on the gig to match.
            cursor.execute(
                "SELECT artist_type, band_formats, styles, requires_equipment FROM gig_slots "
                "WHERE gig_id = ? AND status = 'open'",
                (gig_id,)
            )
            _open_slots_for_filter = [dict(zip(("artist_type","band_formats","styles","requires_equipment"), r))
                                       for r in cursor.fetchall()]

            _MC_TYPES_LC = {"open mic mc", "karaoke mc"}

            # Artists who answered "can't play that night" from a reminder
            # email. Filtered in Python rather than bolted onto the SQL
            # below: these queries bind positionally, and inserting a
            # parameter mid-clause is how you silently shift every bind
            # after it. See backend/services/gig_reminders.py.
            try:
                cursor.execute(
                    "SELECT artist_id FROM gig_artist_declines WHERE gig_id = ?",
                    (gig_id,)
                )
                _declined_ids = {r[0] for r in cursor.fetchall()}
            except Exception:
                _declined_ids = set()

            def _pfx_csv_set(s):
                if not s:
                    return set()
                return {t.strip().lower() for t in str(s).replace(";", ",").split(",") if t.strip()}

            def _pfx_slot_matches(a_type, a_formats, a_styles, a_has_equip, slot):
                _st = (slot.get("artist_type") or "").strip().lower() or (artist_type or "").strip().lower()
                if a_type and _st and _st != a_type.strip().lower():
                    return False
                # MC types skip band_formats + styles entirely.
                if _st not in _MC_TYPES_LC:
                    _sf = _pfx_csv_set(slot.get("band_formats")) or _pfx_csv_set(band_formats)
                    if _sf and not (_sf & _pfx_csv_set(a_formats)):
                        return False
                    _ss = _pfx_csv_set(slot.get("styles")) or _pfx_csv_set(styles)
                    if _ss and not (_ss & _pfx_csv_set(a_styles)):
                        return False
                # Equipment gate — venue-required equipment blocks the
                # artist unless they've opted in.
                _req = slot.get("requires_equipment")
                if _req in (1, True, "1", "true", "True"):
                    if not a_has_equip:
                        return False
                return True

            preferred = []
            for _row in _preferred_pretype:
                _a_id, _a_name, _a_email, _u_id, _a_type, _a_fmts, _a_styles, _a_equip = _row
                if _a_id in _declined_ids:
                    continue
                if _open_slots_for_filter:
                    if not any(_pfx_slot_matches(_a_type, _a_fmts, _a_styles, bool(_a_equip), s)
                               for s in _open_slots_for_filter):
                        continue
                else:
                    # Legacy: match against gig-level fields directly.
                    _sf = _pfx_csv_set(band_formats)
                    if _sf and not (_sf & _pfx_csv_set(_a_fmts)):
                        continue
                    _ss = _pfx_csv_set(styles)
                    if _ss and not (_ss & _pfx_csv_set(_a_styles)):
                        continue
                preferred.append((_a_id, _a_name, _a_email, _u_id, _a_fmts))
            # Add ALL preferred artists to notified_user_ids immediately so radius blast
            # never sends them a duplicate email, even if their email pref is disabled
            notified_user_ids = {p[3] for p in preferred}

            for a_id, artist_name, artist_email, user_id, artist_fmts in preferred:
                # 2026-10-09: every user on the artist, not just the owner.
                # Any of them may be the one who books, and each has their own
                # email_preferences row — so the decision is made per user and
                # the artist is skipped only when nobody wants it.
                cursor.execute("""
                    SELECT u.id, u.email FROM users u
                    WHERE u.email IS NOT NULL AND TRIM(u.email) != '' AND u.id IN (
                        SELECT user_id FROM artists WHERE id = ? AND user_id IS NOT NULL
                        UNION
                        SELECT user_id FROM entity_users
                        WHERE entity_type = 'artist' AND entity_id = ?
                    )
                """, (a_id, a_id))
                _recips = []
                for _uid, _uemail in cursor.fetchall():
                    cursor.execute("""
                        SELECT enabled FROM email_preferences
                        WHERE user_id = ? AND notification_type = ?
                    """, (_uid, template_key))
                    pref = cursor.fetchone()
                    if pref is not None:
                        if pref[0] == 0:
                            continue
                    elif template_key in BLAST_OFF_DEFAULTS:
                        # Default OFF — must explicitly opt in. Currently only
                        # _4w and _2w (long-lead-time blasts) are in this set;
                        # _1w, _36h and cancellation blasts default ON. See
                        # backend/email_service.py for the canonical list.
                        continue
                    _recips.append((_uid, _uemail))
                if not _recips:
                    continue
                # Look up pay override for this preferred artist
                ov_row = cursor.execute(
                    "SELECT pay_dollars_override, pay_cents_override FROM preferred_artists WHERE venue_id=? AND artist_id=? AND status='approved'",
                    (venue_id, a_id)
                ).fetchone()
                effective_pay = pay  # default to published gig pay
                override_amt = None
                if ov_row and ov_row[0] is not None:
                    override_amt = float(ov_row[0]) + float(ov_row[1] or 0) / 100
                    pub_amt = float(pay or 0)
                    effective_pay = max(override_amt, pub_amt)
                # TBD when nothing states a figure. `if effective_pay`
                # printed "0" for both an absent price and a free night,
                # and the template puts a "$" in front of it.
                _eff_stated = _gp.first_stated(effective_pay, pay)
                pay_display = (_gp.PAY_TBD if _eff_stated is None
                               else f"{float(_eff_stated):,.2f}")
                # Per-lineup pricing: the figure and the lineups this
                # recipient would actually get. (None, None) on a gig with
                # no ladder, where everything below stands as it was.
                _q_pay, _q_lineups = _gp.quote_for_artist(
                    _gig_row, {"band_formats": artist_fmts},
                    override_dollars=override_amt)
                variables = {
                    'artist_name': artist_name, 'venue_name': venue_name,
                    'artist_id': str(a_id), 'venue_id': str(venue_id),
                    'gig_id': str(gig_id), 'blast_token': blast_token,
                    'date': format_email_date(date),
                    'start_time': format_time_12hr(start_time),
                    'end_time': format_time_12hr(end_time),
                    # `pay` carries no leading "$" -- the template adds one
                    # -- so the quote loses exactly its first character. A
                    # range keeps its second sign and renders correctly.
                    'pay': (_gp.quote_without_leading_sign(_q_pay)
                            if _q_pay else pay_display),
                    'artist_type': artist_type or '',
                    'title': gig_title or '', 'city': city or '', 'state': state or '',
                    'band_formats': (', '.join(_q_lineups) if _q_lineups else
                                     ', '.join(x.strip() for x in (band_formats or '').split(',') if x.strip())),
                    'styles': ', '.join(x.strip() for x in (styles or '').split(',') if x.strip()),
                    'slots_html': _build_slots_html_for_scheduler(
                        cursor, gig_id, effective_pay, artist_type, band_formats,
                        styles, artist_override_pay=override_amt,
                        gig_row=_gig_row, artist_row={"band_formats": artist_fmts}),
                    **venue_vars,
                }
                if _digest_mode:
                    # Digest path: enqueue and move on. Send happens
                    # in send_daily_artist_digest at the artist's
                    # local 9 AM.
                    from backend.services.open_gig_digest import enqueue_open_gig_for_artist
                    if enqueue_open_gig_for_artist(
                        cursor, user_id=user_id, artist_id=a_id,
                        gig_id=gig_id, venue_id=venue_id,
                        notification_key=notification_key, via_radius=False
                    ):
                        sent_count += 1
                    notified_user_ids.add(user_id)
                else:
                    subject = render_template(template['subject'], variables)
                    body    = render_template(template['body'], variables)
                    _ok = False
                    for _uid, _uemail in _recips:
                        if send_email(smtp_config, _uemail, subject, body,
                                      # The unsubscribe token must carry the EXACT string
                                      # this sender checks in email_preferences, which is
                                      # `template_key` ('venue_open_gig_1w'), not
                                      # `notification_key` ('open_gig_1w'). Mint the wrong
                                      # one and the link writes a row nothing ever reads:
                                      # the recipient is told they are unsubscribed and
                                      # keeps getting the mail — worse than having no
                                      # unsubscribe at all, and a strong spam signal.
                                      unsub_user_id=_uid, unsub_type=template_key,
                                      template_key=template_key):
                            _ok = True
                    if _ok:
                        sent_count += 1
                        notified_user_ids.add(user_id)

            # ── blast_all: also notify all matching artists within radius ──
            if blast_all_en and vlat and vlon:
                # Bounding-box pre-filter — avoids full-table Python scan
                _lat_d = blast_all_mi / 69.0
                _lon_d = blast_all_mi / (69.0 * _math.cos(_math.radians(vlat)))
                cursor.execute("""
                    SELECT a.id, a.name, a.artist_type, a.latitude, a.longitude, u.email, u.id as user_id,
                           a.band_formats, a.styles,
                           COALESCE(a.has_own_equipment, 0) as has_own_equipment
                    FROM artists a JOIN users u ON u.id = a.user_id
                    WHERE a.latitude  BETWEEN ? AND ?
                      AND a.longitude BETWEEN ? AND ?
                      AND a.latitude  IS NOT NULL
                      AND a.longitude IS NOT NULL
                      AND u.id NOT IN (
                          SELECT u2.id FROM preferred_artists pa2
                          JOIN artists a2 ON a2.id = pa2.artist_id
                          JOIN users u2 ON u2.id = a2.user_id
                          WHERE pa2.venue_id = ? AND pa2.status = 'approved'
                      )
                      AND a.id NOT IN (
                          SELECT artist_id FROM venue_artist_bans WHERE venue_id = ?
                      )
                      AND (? IS NULL OR a.id != ?)
                      -- 2026-10-05: see services/member_availability.py — skip only when
                      -- no member of the band is free that night.
                      AND NOT (
    EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _any_m
    )
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _free_m
        WHERE NOT EXISTS (
            SELECT 1 FROM member_days_off d
            WHERE d.user_id = _free_m.user_id
              AND (d.artist_id = 0 OR d.artist_id = a.id)
              AND date(d.day) = date(?)
        )
    )
                      )
                """, (vlat - _lat_d, vlat + _lat_d,
                      vlon - _lon_d, vlon + _lon_d,
                      venue_id, venue_id,
                      _last_cancelled, _last_cancelled,
                      str(date)[:10]))
                all_artists = cursor.fetchall()
                # Jul 1 2026: fetch open-slot band_formats/styles once
                # so we can format-filter each candidate in Python.
                cursor.execute(
                    "SELECT artist_type, band_formats, styles, requires_equipment FROM gig_slots "
                    "WHERE gig_id = ? AND status = 'open'",
                    (gig_id,)
                )
                _open_slots_fmt = [dict(zip(("artist_type","band_formats","styles","requires_equipment"), r))
                                    for r in cursor.fetchall()]
                _BA_MC = {"open mic mc", "karaoke mc"}

                def _ba_csv_set(_s):
                    if not _s:
                        return set()
                    return {t.strip().lower() for t in str(_s).replace(";", ",").split(",") if t.strip()}

                def _ba_slot_matches(_a_type, _a_fmts, _a_styles, _a_has_equip, _slot):
                    _st = (_slot.get("artist_type") or "").strip().lower() or (artist_type or "").strip().lower()
                    if _a_type and _st and _st != _a_type.strip().lower():
                        return False
                    if _st not in _BA_MC:
                        _sf = _ba_csv_set(_slot.get("band_formats")) or _ba_csv_set(band_formats)
                        if _sf and not (_sf & _ba_csv_set(_a_fmts)):
                            return False
                        _ss = _ba_csv_set(_slot.get("styles")) or _ba_csv_set(styles)
                        if _ss and not (_ss & _ba_csv_set(_a_styles)):
                            return False
                    _req = _slot.get("requires_equipment")
                    if _req in (1, True, "1", "true", "True") and not _a_has_equip:
                        return False
                    return True
                # FIX (Jul 2026, revised Jul 1 2026): accepted-types
                # must reflect what the artist could actually BOOK. If
                # any open slot has an explicit artist_type, only those
                # types are accepted (gig-level is ignored — it may
                # match a BOOKED slot but that's not bookable). If open
                # slots are all NULL/empty (or the gig has no slot rows),
                # fall back to the gig-level type. Prevents the class of
                # bug where a mixed gig with a booked LB slot and open
                # Comedian slot blasted LB artists.
                _accepted_types = set()
                cursor.execute(
                    "SELECT DISTINCT artist_type FROM gig_slots WHERE gig_id = ? AND status = 'open' AND artist_type IS NOT NULL AND TRIM(artist_type) != ''",
                    (gig_id,)
                )
                _explicit_slot_types = [(_st[0] or "").strip().lower()
                                        for _st in cursor.fetchall() if _st[0]]
                if _explicit_slot_types:
                    _accepted_types.update(_explicit_slot_types)
                    # Also count open slots whose artist_type is NULL/empty
                    # (they inherit from gig-level).
                    cursor.execute(
                        "SELECT 1 FROM gig_slots WHERE gig_id = ? AND status = 'open' AND (artist_type IS NULL OR TRIM(artist_type) = '') LIMIT 1",
                        (gig_id,)
                    )
                    if cursor.fetchone() and artist_type:
                        _accepted_types.add(artist_type.strip().lower())
                else:
                    # No explicit-type open slots — fall back to gig-level.
                    if artist_type:
                        _accepted_types.add(artist_type.strip().lower())
                for a_id, a_name, a_type, alat, alon, a_email, user_id, a_fmts, a_styles, a_equip in all_artists:
                    if user_id in notified_user_ids:
                        continue
                    if a_id in _declined_ids:
                        continue
                    # Type filter — at least one of gig-level / slot-level
                    # accepted types must match the artist's type.
                    if not a_type:
                        continue
                    if _accepted_types and a_type.strip().lower() not in _accepted_types:
                        continue
                    # Jul 1 2026: band_formats + styles + equipment filter
                    # — require at least one OPEN slot the artist matches
                    # (mirrors _artist_matches_slot in gig_hold.py).
                    if _open_slots_fmt:
                        if not any(_ba_slot_matches(a_type, a_fmts, a_styles, bool(a_equip), s)
                                    for s in _open_slots_fmt):
                            continue
                    else:
                        _sf = _ba_csv_set(band_formats)
                        if _sf and not (_sf & _ba_csv_set(a_fmts)):
                            continue
                        _ss = _ba_csv_set(styles)
                        if _ss and not (_ss & _ba_csv_set(a_styles)):
                            continue
                    # Precise haversine on small candidate set
                    R = 3958.8
                    lat1,lon1 = _math.radians(vlat), _math.radians(vlon)
                    lat2,lon2 = _math.radians(alat), _math.radians(alon)
                    dlat,dlon = lat2-lat1, lon2-lon1
                    a_ = _math.sin(dlat/2)**2 + _math.cos(lat1)*_math.cos(lat2)*_math.sin(dlon/2)**2
                    dist = R * 2 * _math.asin(_math.sqrt(a_))
                    if dist > blast_all_mi:
                        continue
                    cursor.execute("""
                        SELECT enabled FROM email_preferences
                        WHERE user_id = ? AND notification_type = ?
                    """, (user_id, template_key))
                    pref = cursor.fetchone()
                    if pref is not None:
                        if pref[0] == 0:
                            continue
                    elif template_key in BLAST_OFF_DEFAULTS:
                        # Default OFF (see preferred-artist branch above for
                        # rationale + canonical constant in email_service.py).
                        continue
                    variables = {
                        'artist_name': a_name, 'venue_name': venue_name,
                        'artist_id': str(a_id), 'venue_id': str(venue_id),
                        'gig_id': str(gig_id), 'blast_token': blast_token,
                        'date': format_email_date(date),
                        'start_time': format_time_12hr(start_time),
                        'end_time': format_time_12hr(end_time),
                        'pay': pay or '0', 'artist_type': artist_type or '',
                        'title': gig_title or '', 'city': city or '', 'state': state or '',
                        'band_formats': ', '.join(x.strip() for x in (band_formats or '').split(',') if x.strip()),
                        'styles': ', '.join(x.strip() for x in (styles or '').split(',') if x.strip()),
                        'radius_miles': str(blast_all_mi),
                        'slots_html': _build_slots_html_for_scheduler(cursor, gig_id, pay, artist_type, band_formats, styles),
                        **venue_vars,
                    }
                    if _digest_mode:
                        # Radius-blast path — enqueue with via_radius=1
                        # so the morning digest shows an "in your area"
                        # badge for these gigs.
                        from backend.services.open_gig_digest import enqueue_open_gig_for_artist
                        if enqueue_open_gig_for_artist(
                            cursor, user_id=user_id, artist_id=a_id,
                            gig_id=gig_id, venue_id=venue_id,
                            notification_key=notification_key, via_radius=True
                        ):
                            sent_count += 1
                    else:
                        subject = render_template(template['subject'], variables)
                        body    = render_template(template['body'], variables)
                        if send_email(smtp_config, a_email, subject, body,
                                      unsub_user_id=user_id, unsub_type=template_key,
                                      template_key=template_key):
                            sent_count += 1

            cursor.execute("""
                INSERT OR IGNORE INTO gig_email_log (gig_id, venue_id, notification_key, sent_for_date, recipient_count)
                VALUES (?, ?, ?, ?, ?)
            """, (gig_id, venue_id, notification_key, target_date_str, sent_count))
            cursor.connection.commit()


def process_radius_blast(cursor, smtp_config):
    """36hr before gig start: email all matching artists within radius_miles of venue.

    Jul 2026: 36h interval hard-wired (time_value/time_unit columns now dormant).
    Radius is still venue-configurable via venue_email_notifications.radius_miles.
    """
    logger.info("[SCHED] process_radius_blast running")
    import math

    # Get all active venues — read enable flag + radius_miles only.
    cursor.execute("""
        SELECT v.id as venue_id,
               COALESCE(ven.radius_miles, 20) as radius_miles
        FROM venues v
        LEFT JOIN venue_email_notifications ven
            ON ven.venue_id = v.id AND ven.notification_key = 'radius_blast'
        WHERE COALESCE(ven.enabled, 1) = 1
          AND COALESCE(v.payment_status, 'active') != 'suspended'
          -- 2026-11-21: see process_open_gig_notifications. The widest
          -- blast on the platform -- every artist within N miles, with
          -- frequency limits waived -- is the worst one to send about a
          -- date whose venue intends to fill it by hand.
          AND """ + _bm_not_vb("v") + """
    """)
    venue_settings = cursor.fetchall()

    # Use the open-gig 36h template — this is a live open gig blast, NOT a cancellation.
    # 'cancelled_gig_radius_blast' is the wrong template; it contains cancellation language.
    template = get_template(cursor, 'venue_open_gig_36h')
    if not template:
        # Fall back to radius blast template if 36h template not configured
        template = get_template(cursor, 'cancelled_gig_radius_blast')
    if not template:
        logger.warning("[SCHED] process_radius_blast: no template found (tried venue_open_gig_36h, cancelled_gig_radius_blast)")
        return

    tz = get_platform_timezone()
    now = datetime.now(tz)

    for venue_row in venue_settings:
        venue_id     = venue_row[0]
        radius_miles = venue_row[1] or 20

        # Jul 2026: 36h hard-wired.
        hours_before = 36
        window_start = now + timedelta(hours=hours_before - 2.0)
        window_end   = now + timedelta(hours=hours_before + 2.0)

        cursor.execute("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.notes, g.artist_type,
                   v.venue_name, v.city, v.state, v.latitude, v.longitude,
                   g.last_cancelled_artist_id, g.band_formats, g.styles
            FROM gigs g
            -- A test venue never solicits real artists; see the note in
            -- scheduler.process_open_gig_notifications.
            JOIN venues v ON v.id = g.venue_id AND COALESCE(v.is_test, 0) = 0
            -- 2026-11-23: and not a venue that has hidden itself.
            -- The switch's own copy promises no blast and no digest
            -- goes out about a hidden venue; this is that promise.
            -- Spelled out rather than imported because these sweeps
            -- run on a raw DBAPI connection with no bound params.
            AND COALESCE(v.is_live, 1) = 1
            WHERE g.venue_id = ?
              AND g.status = 'open'
              -- Jul 2026: dropped `AND (g.artist_id IS NULL OR g.artist_id = '')`
              -- guard (same rationale as process_open_gig_notifications). Multi-
              -- slot gigs with partial bookings can retain a stale gigs.artist_id;
              -- their still-open slots need to be radius-blasted.
              -- Skip held gigs — see explanation in process_open_gig_notifications.
              AND (g.hold_status IS NULL OR g.hold_status NOT IN ('active', 'exhausted'))
              -- And drafts (2026-11-20): an unpublished gig must not
              -- be blasted to anybody. Rule lives in
              -- services/gig_visibility.py.
              """ + _gv_pub("g") + """
              AND g.id NOT IN (
                  SELECT gig_id FROM gig_email_log WHERE notification_key = 'radius_blast'
              )
        """, (venue_id,))

        gigs = cursor.fetchall()
        for gig in gigs:
            gig_id, date, start_time, end_time, pay, gig_notes, artist_type, venue_name, city, state, vlat, vlon, _last_cancelled, band_formats, styles = gig

            # Parse gig start as platform-local naive datetime, then make it timezone-aware
            # so it can be compared directly with window_start/window_end
            try:
                gig_dt_str = f"{date} {(start_time or '00:00')[:5]}"
                gig_dt_naive = datetime.strptime(gig_dt_str, "%Y-%m-%d %H:%M")
                gig_dt = gig_dt_naive.replace(tzinfo=tz)
            except Exception:
                continue
            in_catchup_r = (gig_dt > now + timedelta(hours=1)) and (gig_dt <= now + timedelta(hours=hours_before + 2.0))
            if not (window_start <= gig_dt <= window_end) and not in_catchup_r:
                continue

            # Mark frequency exempt and set blast token so calendars show yellow bubble
            import secrets as _secrets
            blast_token = _secrets.token_urlsafe(32)
            cursor.execute(
                "UPDATE gigs SET frequency_exempt = 1, radius_blast_token = ? WHERE id = ?",
                (blast_token, gig_id)
            )

            # Bounding-box pre-filter — avoids full-table Python scan
            _lat_d2 = radius_miles / 69.0
            _lon_d2 = radius_miles / (69.0 * math.cos(math.radians(vlat))) if vlat else _lat_d2
            cursor.execute("""
                SELECT a.id, a.name, a.artist_type, a.latitude, a.longitude, u.email, u.id as user_id,
                       a.band_formats, a.styles,
                       COALESCE(a.has_own_equipment, 0) as has_own_equipment
                FROM artists a
                JOIN users u ON u.id = a.user_id
                WHERE a.latitude  BETWEEN ? AND ?
                  AND a.longitude BETWEEN ? AND ?
                  AND a.latitude  IS NOT NULL
                  AND a.longitude IS NOT NULL
                  AND a.id NOT IN (
                      SELECT artist_id FROM venue_artist_bans WHERE venue_id = ?
                  )
                  AND (? IS NULL OR a.id != ?)
                  -- 2026-10-05: see services/member_availability.py — skip only when
                  -- no member of the band is free that night.
                  AND NOT (
    EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _any_m
    )
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _free_m
        WHERE NOT EXISTS (
            SELECT 1 FROM member_days_off d
            WHERE d.user_id = _free_m.user_id
              AND (d.artist_id = 0 OR d.artist_id = a.id)
              AND date(d.day) = date(?)
        )
    )
                  )
            """, (vlat - _lat_d2, vlat + _lat_d2,
                  vlon - _lon_d2, vlon + _lon_d2, venue_id,
                  _last_cancelled, _last_cancelled,
                  str(date)[:10]))
            all_artists = cursor.fetchall()
            # Jul 1 2026: pull open-slot format/style once for filtering.
            cursor.execute(
                "SELECT artist_type, band_formats, styles, requires_equipment FROM gig_slots "
                "WHERE gig_id = ? AND status = 'open'",
                (gig_id,)
            )
            _rb_open_slots = [dict(zip(("artist_type","band_formats","styles","requires_equipment"), r))
                              for r in cursor.fetchall()]
            _RB_MC = {"open mic mc", "karaoke mc"}

            def _rb_csv_set(_s):
                if not _s:
                    return set()
                return {t.strip().lower() for t in str(_s).replace(";", ",").split(",") if t.strip()}

            def _rb_slot_matches(_a_type, _a_fmts, _a_styles, _a_has_equip, _slot):
                _st = (_slot.get("artist_type") or "").strip().lower() or (artist_type or "").strip().lower()
                if _a_type and _st and _st != _a_type.strip().lower():
                    return False
                if _st not in _RB_MC:
                    _sf = _rb_csv_set(_slot.get("band_formats")) or _rb_csv_set(band_formats)
                    if _sf and not (_sf & _rb_csv_set(_a_fmts)):
                        return False
                    _ss = _rb_csv_set(_slot.get("styles")) or _rb_csv_set(styles)
                    if _ss and not (_ss & _rb_csv_set(_a_styles)):
                        return False
                _req = _slot.get("requires_equipment")
                if _req in (1, True, "1", "true", "True") and not _a_has_equip:
                    return False
                return True

            # FIX (Jul 2026, revised Jul 1 2026): accepted-types must
            # reflect what the artist could actually BOOK — mirror the
            # process_open_gig_notifications logic (see the identical
            # comment in the blast_all branch around line 837).
            _accepted_types_rb = set()
            cursor.execute(
                "SELECT DISTINCT artist_type FROM gig_slots WHERE gig_id = ? AND status = 'open' AND artist_type IS NOT NULL AND TRIM(artist_type) != ''",
                (gig_id,)
            )
            _explicit_rb = [(_st[0] or "").strip().lower() for _st in cursor.fetchall() if _st[0]]
            if _explicit_rb:
                _accepted_types_rb.update(_explicit_rb)
                cursor.execute(
                    "SELECT 1 FROM gig_slots WHERE gig_id = ? AND status = 'open' AND (artist_type IS NULL OR TRIM(artist_type) = '') LIMIT 1",
                    (gig_id,)
                )
                if cursor.fetchone() and artist_type:
                    _accepted_types_rb.add(artist_type.strip().lower())
            else:
                if artist_type:
                    _accepted_types_rb.add(artist_type.strip().lower())
            sent_count = 0
            for a_id, a_name, a_type, alat, alon, a_email, user_id, a_fmts, a_styles, a_equip in all_artists:
                # Match artist type — gig-level OR any open slot
                if not a_type:
                    continue
                if _accepted_types_rb and a_type.strip().lower() not in _accepted_types_rb:
                    continue
                # Jul 1 2026: band_formats + styles + equipment filter.
                if _rb_open_slots:
                    if not any(_rb_slot_matches(a_type, a_fmts, a_styles, bool(a_equip), s)
                                for s in _rb_open_slots):
                        continue
                else:
                    _sf = _rb_csv_set(band_formats)
                    if _sf and not (_sf & _rb_csv_set(a_fmts)):
                        continue
                    _ss = _rb_csv_set(styles)
                    if _ss and not (_ss & _rb_csv_set(a_styles)):
                        continue

                # Precise haversine on small candidate set
                if vlat and vlon:
                    R = 3958.8
                    lat1, lon1 = math.radians(vlat), math.radians(vlon)
                    lat2, lon2 = math.radians(alat), math.radians(alon)
                    dlat = lat2 - lat1
                    dlon = lon2 - lon1
                    a = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
                    dist = R * 2 * math.asin(math.sqrt(a))
                    if dist > radius_miles:
                        continue

                # Check email preference
                cursor.execute("""
                    SELECT enabled FROM email_preferences
                    WHERE user_id = ? AND notification_type = 'cancelled_gig_radius_blast'
                """, (user_id,))
                pref = cursor.fetchone()
                if pref and pref[0] == 0:
                    continue

                venue_vars = _build_venue_detail_vars(cursor, venue_id, gig_notes=gig_notes)
                variables = {
                    'artist_name': a_name,
                    'artist_id': str(a_id),
                    'venue_name': venue_name,
                    'date': format_email_date(date),
                    'start_time': format_time_12hr(start_time),
                    'end_time': format_time_12hr(end_time),
                    'pay': pay or '0',
                    'artist_type': artist_type or '',
                    'city': city or '',
                    'state': state or '',
                    'radius_miles': str(radius_miles),
                    **venue_vars,
                }
                subject = render_template(template['subject'], variables)
                body = render_template(template['body'], variables)
                if send_email(smtp_config, a_email, subject, body,
                              unsub_user_id=user_id,
                              unsub_type='cancelled_gig_radius_blast',
                              template_key='cancelled_gig_radius_blast'):
                    sent_count += 1

            cursor.execute("""
                INSERT OR IGNORE INTO gig_email_log (gig_id, venue_id, notification_key, sent_for_date, recipient_count)
                VALUES (?, ?, 'radius_blast', ?, ?)
            """, (gig_id, venue_id, date, sent_count))
            # Commit immediately so radius_blast_token is visible to calendars right away
            cursor.connection.commit()


def process_review_requests(cursor, smtp_config):
    """
    12 hours after a gig's end_time: email BOTH the venue (rate the artists)
    AND each artist (rate the venue).
    Tracked in gig_email_log with keys 'venue_review_request:{artist_id}' and
    'artist_review_request:{artist_id}'.
    Uses the venue_review_request / artist_review_request email templates.

    2026-11-18: the venue email is ONE email per gig that names EVERY act,
    with a rate button each. It used to name the first artist the query
    happened to return and never mention the second, because the dedup key
    was the gig alone -- so a two-act night produced "How was Fridays Past?"
    and Fifty Proof was never asked about by email at all. Worse, the
    "already reviewed" check also ran on that first artist only: a venue
    that had rated the opener on some earlier gig got no email for the
    night, headliner included.
    """
    try:
        from backend.db import get_db_connection as _raw_db_conn, _IS_POSTGRES, SessionLocal as _SL
        _db = _SL()
        try:
            from backend.email_service import EmailService
            from backend.services.email_dispatch import format_email_date
            es = EmailService(_db)
            # Audit fix (May 2026 part 5): pull from platform_settings.site_url
            # so review-request links don't hardcode gigsfill.com on staging or
            # custom-domain deploys.
            try:
                from sqlalchemy import text as _rv_text
                _su = _db.execute(_rv_text("SELECT setting_value FROM platform_settings WHERE setting_key='site_url' LIMIT 1")).scalar()
                if not _su:
                    _su = _db.execute(_rv_text("SELECT setting_value FROM platform_settings WHERE setting_key='base_url' LIMIT 1")).scalar()
                base_url = (_su or "https://gigsfill.com").strip().rstrip("/")
                if "127.0.0.1" in base_url or "localhost" in base_url:
                    base_url = "https://gigsfill.com"
            except Exception:
                base_url = "https://gigsfill.com"

            # Find booked gigs whose end_time was >=12h ago, <=7 days ago
            # Use end_time if set, else start_time + 2h as fallback
            # Use platform-local time for date comparisons (gig dates stored in platform tz)
            _rv_tz = get_platform_timezone()
            _rv_now = datetime.now(_rv_tz)
            _rv_today = _rv_now.strftime("%Y-%m-%d")
            _rv_7days_ago = (_rv_now - timedelta(days=7)).strftime("%Y-%m-%d")
            _rv_12h_ago = (_rv_now - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M")
            rows = cursor.execute("""
                SELECT DISTINCT
                    g.id as gig_id, g.title, g.date, g.end_time, g.start_time,
                    v.id as venue_id, v.venue_name,
                    vu.id as venue_user_id, vu.email as venue_email,
                    a.id as artist_id, a.name as artist_name,
                    au.id as artist_user_id, au.email as artist_email
                FROM gigs g
                JOIN venues v ON v.id = g.venue_id
                JOIN users vu ON vu.id = v.user_id
                JOIN gig_slots gs ON gs.gig_id = g.id AND gs.status = 'booked'
                JOIN artists a ON a.id = gs.artist_id
                JOIN users au ON au.id = a.user_id
                WHERE g.status IN ('booked', 'completed', 'closed')
                  AND date(g.date) BETWEEN ? AND ?
                  AND (g.date || ' ' || COALESCE(g.end_time, time(g.start_time, '+2 hours')))
                      <= ?
                  AND vu.email IS NOT NULL AND vu.email != ''
                  AND au.email IS NOT NULL AND au.email != ''
            LIMIT 100
            """, (_rv_7days_ago, _rv_today, _rv_12h_ago)).fetchall()

            if not rows:
                return

            # For multi-slot gigs the query returns one row per artist.
            # The venue gets ONE email per gig covering every act it has not
            # rated yet (grouped pass below); each artist gets their own.
            _artist_email_sent = set()  # (gig_id, artist_id) pairs emailed this run

            # ══ Venue side: one email per gig, every act on it ═════════════
            _by_gig = {}
            for row in rows:
                _by_gig.setdefault(row[0], []).append(row)

            from backend.services import gig_artists as _ga
            from backend.routes import review_links as _rl_mod
            for _gid, _grows in _by_gig.items():
                try:
                    _first = _grows[0]
                    _venue_id = _first[5]
                    _venue_name = _first[6] or 'The venue'
                    _venue_user_id = _first[7]
                    _venue_email = _first[8]

                    # Hold off while the money is still coming (2026-11-18).
                    # The venue is charged the day AFTER the gig at
                    # `payout_time` (default 17:00), and that charge email
                    # now carries the rate buttons -- so this sweep, which
                    # fires 12h after the gig ENDED, would otherwise beat
                    # it by about seven hours with a second, emptier email.
                    # A free-trial or self-pay gig has no venue_charge row
                    # at all, is never held, and is asked here: no payment
                    # email ever fires for those nights, so this sweep is
                    # the only thing that asks them.
                    if _rl_mod.money_still_pending(cursor, _gid):
                        logger.info(f"Review ask for gig {_gid} deferred — "
                                    f"the charge has not settled yet")
                        continue

                    # Who still owes a review, resolved in review_links so
                    # this sweep and the two settlement emails cannot drift
                    # into asking different things. It honours a legacy
                    # unsuffixed `venue_review_request` row as covering the
                    # whole gig -- treating that as "not asked" would
                    # re-mail every act on every gig still in the window.
                    _pending = _rl_mod.pending_venue_reviews(
                        cursor, _gid, _venue_id, _venue_user_id, base_url)
                    if not _pending:
                        continue

                    _vars = {
                        # The whole night, so the venue sees who played --
                        # spread FIRST because `artist_names` below must win:
                        # the subject asks about the acts still owed a
                        # review, which is not always everyone who played.
                        **_ga.email_vars(_db, _gid, heading="Who played this date"),
                        "venue_name": _venue_name,
                        "venue_id":   str(_venue_id),
                        "gig_id":     str(_gid),
                        "gig_title":  _first[1] or 'Gig',
                        "gig_date":   format_email_date(str(_first[2] or '')[:10]),
                        # Whichever act the single-artist wording still needs.
                        "artist_name":  _pending[0][1],
                        "review_url":   _pending[0][2],
                        "artist_names": _ga.name_list(
                            [{"artist_name": n} for _k, n, _u in _pending]),
                        "review_buttons": _rl_mod.rate_buttons_html(
                            [(n, u) for _k, n, u in _pending]),
                    }
                    # EVERY user on the venue (2026-11-24). The review
                    # ask went to `venues.user_id` alone, so at a venue
                    # whose manager is an `entity_users` member the
                    # person who actually watched the show was never
                    # asked what they thought of the act.
                    #
                    # This scheduler runs on a raw cursor, not an ORM
                    # session, so the fan-out opens its own session --
                    # and falls back to the single address rather than
                    # mailing nobody if that fails.
                    _review_people = []
                    try:
                        from backend.db import SessionLocal as _SL_rv
                        from backend.utils import get_all_entity_users as _gaeu_rv
                        _rvdb = _SL_rv()
                        try:
                            _review_people = [
                                u for u in _gaeu_rv(_rvdb, 'venue', _venue_id)
                                if u.get("email")]
                        finally:
                            _rvdb.close()
                    except Exception as _rve:
                        logger.warning(f"[REVIEW] venue fan-out failed for "
                                       f"gig {_gid}: {_rve}")
                    if not _review_people and _venue_email:
                        _review_people = [{"email": _venue_email,
                                           "user_id": _venue_user_id}]
                    for _rp in _review_people:
                        es.send_notification_email(
                            user_email=_rp["email"],
                            user_id=_rp["user_id"],
                            notification_type="venue_review_request",
                            variables=_vars
                        )
                    _rl_mod.record_asked(cursor, _gid, _venue_id,
                                         [k for k, _n, _u in _pending])
                    logger.info(f"Venue review request sent to {_venue_email} for gig {_gid} "
                                f"({len(_pending)} artist(s): "
                                f"{', '.join(n for _k, n, _u in _pending)})")
                except Exception as _ve:
                    logger.warning(f"Venue review request failed gig {_gid}: {_ve}")

            # ══ Artist side: one email per artist per gig ══════════════════
            for row in rows:
                gig_id     = row[0]
                gig_title  = row[1] or 'Gig'
                gig_date   = format_email_date(str(row[2] or '')[:10])
                venue_id   = row[5]
                venue_name = row[6] or 'The venue'
                venue_user_id  = row[7]
                venue_email    = row[8]
                artist_id  = row[9]
                artist_name    = row[10] or 'the artist'
                artist_user_id = row[11]
                artist_email   = row[12]

                # ── 2. Artist reviews venue ──────────────────────────────────
                # FIX (May 2026): For multi-slot gigs, dedup must be per-artist.
                # The gig_email_log UNIQUE constraint is (gig_id, notification_key),
                # so we encode the artist_id into the notification_key to give each
                # artist their own dedup row. Legacy rows with notification_key=
                # 'artist_review_request' (no suffix) remain in the DB; the per-
                # artist key naturally ignores them — those past artists won't
                # be re-emailed because the legacy row covered the first artist
                # of each gig and we don't want to spam old gigs with re-sends.
                # Same hold as the venue half: the payout email carries
                # this ask, and it fires when the transfer does.
                if _rl_mod.money_still_pending(cursor, gig_id):
                    continue

                # Resolved in review_links, same as the venue half: it owns
                # the dedup key, the "already reviewed" test, the signed
                # link, AND the two conditions a token must satisfy -- the
                # gig has been played and this artist was on it. The query
                # above is a coarse prefilter; it builds a gig's end as
                # `date || ' ' || end_time`, which on an overnight gig
                # (23:00 -> 01:00, seven of them here) reads as ending the
                # day BEFORE it started, so on its own it would ask for a
                # review hours before the first act went on.
                if (gig_id, artist_id) in _artist_email_sent:
                    continue
                _pend_a = _rl_mod.pending_artist_review(
                    cursor, gig_id, venue_id, artist_id, artist_user_id,
                    venue_name=venue_name, base_url=base_url)
                if not _pend_a:
                    continue
                _ar_key, _ar_vname, review_url_a = _pend_a[0]
                # EVERY user on the ACT, the mirror of the venue fan-out
                # above (2026-11-30). The venue half was fixed on
                # 11-24 -- "the person who actually watched the show was
                # never asked what they thought of the act" -- and this
                # half was left on `artists.user_id`, so on a band only
                # whoever registered it was ever asked about the venue.
                # The dedup key stays per (gig, artist): the ACT is asked
                # once, however many people that is.
                #
                # This scheduler runs on a raw cursor rather than an ORM
                # session, so the fan-out opens its own -- and falls back
                # to the single address rather than asking nobody.
                _ar_people = []
                try:
                    from backend.db import SessionLocal as _SL_ar
                    from backend.utils import get_all_entity_users as _gaeu_ar
                    _ardb = _SL_ar()
                    try:
                        _ar_people = [u for u in (_gaeu_ar(_ardb, 'artist',
                                                           artist_id) or [])
                                      if u.get("email")]
                    finally:
                        _ardb.close()
                except Exception as _are:
                    logger.warning(f"[REVIEW] artist fan-out failed for "
                                   f"gig {gig_id}: {_are}")
                if not _ar_people and artist_email:
                    _ar_people = [{"email": artist_email,
                                   "user_id": artist_user_id}]
                try:
                    for _arp in _ar_people:
                        es.send_notification_email(
                            user_email=_arp["email"],
                            user_id=_arp["user_id"],
                            notification_type="artist_review_request",
                            variables={
                                "artist_name":  artist_name,
                                "venue_name":   venue_name,
                                "gig_title":    gig_title,
                                "gig_date":     gig_date,
                                "gig_id":       str(gig_id),
                                "review_url":   review_url_a,
                                "review_buttons": _rl_mod.rate_buttons_html(
                                    [(_ar_vname, review_url_a)]),
                            }
                        )
                    _rl_mod.record_asked(cursor, gig_id, venue_id, [_ar_key])
                    _artist_email_sent.add((gig_id, artist_id))
                    logger.info(f"Artist review request sent to "
                                f"{len(_ar_people)} user(s) on artist "
                                f"{artist_id} for gig {gig_id}")
                except Exception as e:
                    logger.warning(f"Artist review request failed gig {gig_id} artist {artist_id}: {e}")

            cursor.connection.commit()
        finally:
            _db.close()

    except Exception as e:
        logger.error(f"process_review_requests error: {e}")



def process_waitlist_expirations():
    """
    Runs every hour.
    1. Clears waitlist entries for past or fully-gone gigs.
    2. Advances expired offers to the next artist.
    """
    try:
        from backend.db import SessionLocal
        from sqlalchemy import text as sa_text
        db = SessionLocal()
        try:
            # Clean up waitlist for past gigs (gig end time passed) or gigs that no longer exist
            # Use platform-local date so gigs tonight aren't pruned early due to UTC offset
            _wl_tz = get_platform_timezone()
            _wl_now = datetime.now(_wl_tz)
            _wl_today = _wl_now.strftime("%Y-%m-%d")
            _wl_time  = _wl_now.strftime("%H:%M")
            # A PICK outlives this sweep (2026-11-30). `picked_slot_id`
            # lives on the row being deleted, so clearing it at the gig's
            # start destroyed the venue's record of who they had chosen
            # TWO DAYS before `_prune_expired_unbooked_gigs` deletes the
            # gig itself -- leaving a passed night on the calendar with no
            # trace of what had been arranged for it. The owner's
            # question that found this: *"if the date passes without it
            # being finalized, what do we do about the gig?"*
            #
            # Kept only while the night went UNFILLED. Once a slot is
            # booked the waitlist data really is spent, and keeping it
            # would accumulate rows on every past booked gig forever --
            # these sweeps exist for exactly that.
            db.execute(sa_text("""
                DELETE FROM gig_waitlist
                WHERE (
                        gig_id NOT IN (SELECT id FROM gigs)
                     OR gig_id IN (
                           SELECT id FROM gigs WHERE
                               date < :wl_today
                               OR (date = :wl_today AND (
                                   CASE
                                     WHEN end_time IS NOT NULL THEN end_time <= :wl_time
                                     WHEN start_time IS NOT NULL THEN time(start_time, '+4 hours') <= :wl_time
                                     ELSE 0
                                   END
                               ))
                       )
                  )
                  AND NOT (
                        picked_slot_id IS NOT NULL
                    AND gig_id IN (SELECT id FROM gigs)
                    AND NOT EXISTS (
                            SELECT 1 FROM gig_slots gs
                             WHERE gs.gig_id = gig_waitlist.gig_id
                               AND gs.status IN ('booked', 'pending_contract',
                                                 'awaiting_venue_contract',
                                                 'pending_venue_approval'))
                  )
            """), {"wl_today": _wl_today, "wl_time": _wl_time})
            db.commit()

            expired = db.execute(sa_text("""
                SELECT w.id, w.gig_id, w.artist_id
                FROM gig_waitlist w
                JOIN gigs g ON g.id = w.gig_id
                WHERE w.offer_sent = 1
                  AND w.offer_token IS NOT NULL
                  AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                  AND datetime(w.offer_expires_at) < datetime('now')
                  AND g.status = 'open'
                  -- Hold-source rows are handled by gig_hold.process_hold_offers
                  -- (different lifecycle: offer_declined=1 marker, not row delete).
                  -- This block only handles the legacy cancellation waitlist.
                  AND (w.source IS NULL OR w.source = 'cancellation')
            """)).mappings().all()

            for row in expired:
                try:
                    logger.info(f"[WAITLIST] Offer expired for artist {row['artist_id']} on gig {row['gig_id']} — advancing (timeout, NOT marked declined)")
                    # Delete the row — timed-out artists didn't actively decline,
                    # so they should still receive the open-gig blast if waitlist exhausts.
                    db.execute(sa_text(
                        "DELETE FROM gig_waitlist WHERE id = :wid"
                    ), {"wid": row["id"]})
                    db.commit()
                    from backend.routes.waitlist import advance_waitlist_offer
                    advance_waitlist_offer(db, row["gig_id"])
                except Exception as e:
                    logger.error(f"[WAITLIST] Error advancing expired offer for gig {row['gig_id']}: {e}")
                    # 2026-12-17: a plain rollback, unlike the request-path
                    # sites: this function owns its session, so there is no
                    # caller's work to preserve. Minor by comparison -- the
                    # next iteration commits a statement later, and the
                    # `finally: db.close()` would release it on the way out --
                    # but this is the unit whose hourly sweep a held lock
                    # killed outright on 2026-12-07.
                    db.rollback()
        finally:
            db.close()
    except Exception as e:
        logger.error(f"process_waitlist_expirations error: {e}")

def run_scheduled_emails():
    """Main scheduler function — processes all automated email types.
    Each function runs in its own try/except so one failure cannot block others."""
    print("[SCHED] run_scheduled_emails fired", flush=True)
    conn = None
    try:
        conn = _raw_db_conn()
        cursor = conn.cursor()

        smtp_config = get_smtp_settings(cursor)
        from backend.email_service import transport_needs_password
        if not smtp_config['username'] or (transport_needs_password()
                                           and not smtp_config['password']):
            # Audit fix (May 2026 part 3): elevate to ERROR (was WARNING)
            # so the gap is visible in journalctl filters that admins use
            # to look for failures. The previous WARNING blended in with
            # routine startup noise — operators didn't notice when blasts
            # had been silently skipped for hours.
            logger.error(
                "[SCHED] SMTP NOT CONFIGURED — all hourly email blasts "
                "(gig confirmations, open-gig notifications, blasts) are "
                "being SKIPPED. Configure SMTP in admin settings."
            )
            print("[SCHED][ERROR] SMTP not configured — email blasts skipped", flush=True)
            return

        def _run(fn, label):
            try:
                fn()
                conn.commit()
            except Exception as _e:
                logger.error(f"[SCHED] {label} failed: {_e}", exc_info=True)

        _run(lambda: process_gig_confirmation(cursor, smtp_config),         "process_gig_confirmation")
        _run(lambda: process_open_gig_notifications(cursor, smtp_config, 'open_gig_4w'),  "open_gig_4w")
        _run(lambda: process_open_gig_notifications(cursor, smtp_config, 'open_gig_2w'),  "open_gig_2w")
        _run(lambda: process_open_gig_notifications(cursor, smtp_config, 'open_gig_1w'),  "open_gig_1w")
        _run(lambda: process_open_gig_notifications(cursor, smtp_config, 'open_gig_36h'), "open_gig_36h")
        # NOTE (May 2026): process_radius_blast was removed from the hourly loop because
        # it overlaps with process_open_gig_notifications('open_gig_36h') — both fire at
        # 36h before gig start with the same `venue_open_gig_36h` template, producing
        # duplicate emails for any preferred artist who's also in the venue's radius.
        # The cancellation case (artist cancels last-minute → blast nearby artists) is
        # handled synchronously by `fire_cancelled_gig_blast` in routes/gigs.py, which
        # has its own dedup via gig_email_log notification_keys 'cancelled_blast' and
        # 'radius_blast'. The function `process_radius_blast` is kept in this file so
        # past references (e.g. log scrapers) don't break, but it's no longer scheduled.
        _run(lambda: process_review_requests(cursor, smtp_config),          "process_review_requests")
        # Jun 19 2026: the open-gig digest, one consolidated email per
        # artist. WEEKLY since 2026-12-01 -- Monday morning at the artist's
        # own 6am, with a one-day catch-up tail so a restart does not cost
        # the whole week. `open_gig_digest_frequency` = 'daily' is the
        # revert, in admin Platform Settings. No-op when the feature flag is
        # off OR when nobody's local clock says it is time.
        def _send_digest():
            from backend.services.open_gig_digest import send_daily_artist_digest, prune_old_queue_rows
            send_daily_artist_digest(cursor, smtp_config)
            prune_old_queue_rows(cursor, days=30)
        _run(_send_digest, "send_daily_artist_digest")

        # 2026-12-01: the venue's side of the same beat. The owner, after
        # asking whether the venue was getting one of these every night:
        # *"ONce a week, update on things, like the artist gets, gigs coming
        # up over the next month, and, a list of gigs that are unpublished or
        # unbooked depending on the venue user setting."*
        #
        # Safe on an hourly tick: the week is claimed by an atomic INSERT on
        # `venue_digest_log`'s UNIQUE(venue_id, week) BEFORE anything is
        # mailed, so a venue gets at most one however often this runs and
        # whichever scheduler process gets there first. Monday at the
        # VENUE's 6am, which is not this droplet's Monday -- UTC is already
        # Monday for eight hours of every US Sunday evening.
        def _send_venue_digest():
            from backend.services.venue_digest import send_weekly_venue_digest
            n = send_weekly_venue_digest(conn, smtp_config)
            if n:
                logger.info(f"[SCHED] weekly venue updates sent to {n} venue(s)")
        _run(_send_venue_digest, "send_weekly_venue_digest")

        # Morning-of demo reminders. Fires per prospect at 6 AM in their
        # local timezone on the calendar day of their demo. Idempotent
        # via demo_requests.reminder_sent_at, so calling every scheduler
        # tick is safe.
        # Weekly "is your availability up to date?" nudge to band members.
        # Monday 10:00 Pacific. Triggered by each member's coverage horizon,
        # not by how long since they last clicked — see
        # services/availability_reminder.py for why those differ. Idempotent:
        # last_sent_at rate-limits to one per member per week regardless of how
        # often this runs.
        def _send_availability_reminders():
            from datetime import datetime as _dt
            try:
                from zoneinfo import ZoneInfo
                local = _dt.now(ZoneInfo("America/Los_Angeles"))
            except Exception as e:
                logger.warning(f"[SCHED] availability_reminder tz load failed: {e}")
                return
            # Monday 10:00 Pacific is when this is meant to go, but the job
            # only runs when a scheduler tick lands inside the window — and
            # ticks are hourly, so exactly ONE tick per week fell inside
            # `hour == 10`. Miss it (a restart, or an exception in an earlier
            # job in the same run) and the whole week was skipped with nothing
            # logged anywhere. (2026-10-05)
            #
            # Widened to any tick from 10:00 onward, Monday through Wednesday.
            # Repeats are impossible regardless: members_needing_reminder
            # excludes anyone whose last_sent_at is within MIN_GAP_DAYS (7),
            # so the first tick that gets through sends, and every later tick
            # that week finds nobody due.
            #
            # Tue/Wed are the catch-up tail for a Monday lost entirely, and it
            # stops there on purpose — a weekly nudge arriving on Friday is
            # not the weekly nudge. 10:00 applies to those days too, so a
            # catch-up never lands at 1am.
            if local.hour < 10 or local.weekday() > 2:
                return
            from backend.services.availability_reminder import send_availability_reminders
            send_availability_reminders(cursor, smtp_config)
        _run(_send_availability_reminders, "send_availability_reminders")

        def _youtube_autoimport():
            from backend.routes.artists import run_youtube_autoimport
            n = run_youtube_autoimport(cursor)
            if n:
                logger.info(f"[SCHED] youtube auto-import added {n} videos")
        _run(_youtube_autoimport, "youtube_autoimport")

        def _send_demo_reminders():
            from backend.routes.demo_requests import send_pending_demo_reminders
            send_pending_demo_reminders(cursor)
        _run(_send_demo_reminders, "send_pending_demo_reminders")

        # Daily 6 AM Pacific admin digest — one email listing every
        # unresponded (status='pending') demo request with per-slot
        # Accept buttons. Skipped when there are no pending rows.
        # Idempotent via platform_settings.admin_pending_demo_digest_last_date
        # (stamped after each send with today's Pacific YYYY-MM-DD).
        # 2026-07-25.
        def _send_admin_pending_digest():
            from datetime import datetime as _dt
            try:
                from zoneinfo import ZoneInfo
                pacific = ZoneInfo("America/Los_Angeles")
                local = _dt.now(pacific)
            except Exception as e:
                logger.warning(f"[SCHED] admin_pending_demo_digest tz load failed: {e}")
                return
            if local.hour != 6:
                return
            today = local.strftime("%Y-%m-%d")
            cursor.execute(
                "SELECT setting_value FROM platform_settings WHERE setting_key = 'admin_pending_demo_digest_last_date'"
            )
            r = cursor.fetchone()
            last_date = (r[0] if r else "") or ""
            if last_date == today:
                return  # already sent today
            from backend.routes.demo_requests import send_admin_pending_demo_digest
            result = send_admin_pending_demo_digest(cursor)
            # Stamp on any non-error outcome (including "nothing to send" = 0)
            # so we don't re-check every tick within the 6 AM hour. -1 = error;
            # leave the marker so we retry on the next tick.
            if result >= 0:
                cursor.execute(
                    "UPDATE platform_settings SET setting_value = ? WHERE setting_key = 'admin_pending_demo_digest_last_date'",
                    (today,)
                )
                if cursor.rowcount == 0:
                    cursor.execute(
                        "INSERT INTO platform_settings (setting_key, setting_value) VALUES (?, ?)",
                        ('admin_pending_demo_digest_last_date', today)
                    )
        _run(_send_admin_pending_digest, "send_admin_pending_demo_digest")

        # Auto-mark scheduled demos as `completed` once their scheduled
        # time + 60 min has passed. Admin can click the pill in the
        # panel and switch to `no_show` if the prospect didn't join.
        def _mark_completed_demos():
            from backend.routes.demo_requests import mark_completed_demos
            mark_completed_demos(cursor)
        _run(_mark_completed_demos, "mark_completed_demos")

        # 2026-08-02: Prune external-gig flyers whose gig date is >30 days
        # past. Long enough for fans to have gone + a buffer for the
        # artist's calendar view. Deletes the file on disk and clears the
        # DB pointer — the gig row itself stays so the artist's history
        # 2026-08-21: prune truly-expired unbooked open gigs so the DB
        # doesn't accumulate them forever. Historic problem: a venue
        # posts a gig, no artist books, the date passes, gig sits at
        # status='open' indefinitely — cluttering public calendars,
        # digest queues, activity counters. Safe to hard-delete because
        # by the time this fires:
        #   • date is >= 2 days in the past (venue-local tz)
        #   • status is still 'open' (never advanced past that)
        #   • ZERO slots reached a booked/contracted state
        #   • ZERO transactions of any kind exist (money never moved)
        # 2-day buffer prevents tz-edge accidental deletion of gigs
        # posted for "tonight." delete_gig_completely handles all the
        # ancillary cleanup (waitlist, notifications, flyers, contracts,
        # message threads, digest queue rows via FK cascade).
        def _prune_expired_unbooked_gigs():
            from backend.db import SessionLocal as _EPSL
            from backend.services.gig_cleanup import delete_gig_completely as _epdel
            from sqlalchemy import text as _ep_text
            _epdb = _EPSL()
            try:
                # Cutoff: today (platform-local) minus 2 days. Venue-local
                # would be more precise but requires per-venue tz lookup;
                # 2-day buffer absorbs the max tz offset (~14h) comfortably.
                _cutoff_local = datetime.now(get_platform_timezone()).strftime("%Y-%m-%d")
                targets = _epdb.execute(_ep_text("""
                    SELECT g.id FROM gigs g
                    WHERE g.status = 'open'
                      AND date(g.date) < date(:today, '-2 days')
                      AND NOT EXISTS (
                          SELECT 1 FROM gig_slots gs
                          WHERE gs.gig_id = g.id
                            AND gs.status IN ('booked', 'pending_contract',
                                              'awaiting_venue_contract',
                                              'pending_venue_approval')
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM transactions t WHERE t.gig_id = g.id
                      )
                """), {"today": _cutoff_local}).fetchall()
                pruned = 0
                for row in targets:
                    _gid = row[0]
                    try:
                        _epdel(_epdb, _gid)
                        _epdb.execute(_ep_text("DELETE FROM gigs WHERE id = :gid"), {"gid": _gid})
                        _epdb.commit()
                        pruned += 1
                    except Exception as _e_del:
                        _epdb.rollback()
                        logger.warning(f"[SCHED] expired-gig prune: failed to delete gig {_gid}: {_e_del}")
                if pruned:
                    logger.info(f"[SCHED] pruned {pruned} expired unbooked open gig(s) (cutoff {_cutoff_local} -2 days)")
            finally:
                _epdb.close()
        _run(_prune_expired_unbooked_gigs, "prune_expired_unbooked_gigs")

        # 2026-09-16: replaced auto-approve tiers with reminder emails.
        # Previously, a non-preferred booking sitting in pending_venue_approval
        # would be auto-approved after 30 min / 2 h / 6 h if the gig was
        # within 36h. Auto-approval was risky ("we booked an unvetted artist
        # for you because you didn't respond") and quietly overrode the whole
        # point of the approval toggle. Now: venue is nagged at 3 days,
        # 2 days, and 1 day before the gig starts if the request is still
        # pending. Nothing auto-approves. If the venue never acts, the slot
        # stays pending until gig start — venue's responsibility.
        #
        # `reminder_tier_sent` on pending_approval_tokens tracks progress:
        #   0 = none sent   → will send 3d/2d/1d whichever tier applies now
        #   1 = 3d sent     → will send 2d or 1d
        #   2 = 2d sent     → will send 1d
        #   3 = 1d sent     → nothing more to send
        # Requests made INSIDE a tier's window skip prior tiers (a request
        # made 2.5 days out will only get the 2d + 1d reminders; the 3d
        # ship already sailed).
        #
        # The scan can't filter on gigs.status alone: book_slot marks the
        # umbrella gig 'booked' once no slot is 'open', and a slot sitting
        # in pending_venue_approval doesn't count as open. So a 2-slot gig
        # with one slot pending and one booked reads as 'booked' at the gig
        # level while still needing reminders. The EXISTS clause catches
        # that case (and keeps the token eligible for cleanup at gig start).
        def _remind_pending_venue_approvals():
            from backend.db import SessionLocal as _RPSL
            from sqlalchemy import text as _rp_text
            from datetime import datetime as _rp_dt
            from backend.utils import get_venue_timezone, utcnow_naive as _utcnow_naive
            _rpdb = _RPSL()
            try:
                rows = _rpdb.execute(_rp_text("""
                    SELECT pt.token, pt.gig_id, pt.artist_id, pt.created_at,
                           COALESCE(pt.reminder_tier_sent, 0) as tier_sent,
                           pt.last_weekly_reminder_at as last_weekly_at,
                           g.date as gig_date, g.start_time as gig_start,
                           g.venue_id
                    FROM pending_approval_tokens pt
                    JOIN gigs g ON g.id = pt.gig_id
                    WHERE g.status IN ('pending_venue_approval', 'open')
                       OR EXISTS (
                           SELECT 1 FROM gig_slots gs
                           WHERE gs.gig_id = pt.gig_id
                             AND gs.artist_id = pt.artist_id
                             AND gs.status = 'pending_venue_approval'
                       )
                """)).mappings().all()
                sent_count = 0
                for r in rows:
                    try:
                        _tz = get_venue_timezone(_rpdb, r["venue_id"])
                        _now_local = _rp_dt.now(_tz).replace(tzinfo=None)
                        _d = str(r["gig_date"])[:10]
                        _t = str(r["gig_start"] or "00:00")[:5]
                        try:
                            _gs = _rp_dt.fromisoformat(f"{_d}T{_t}")
                        except Exception:
                            continue
                        _hours_until_gig = (_gs - _now_local).total_seconds() / 3600.0
                        if _hours_until_gig <= 0:
                            # Gig has started (or passed) with no venue action;
                            # drop the stale token so we stop scanning it.
                            _rpdb.execute(_rp_text(
                                "DELETE FROM pending_approval_tokens WHERE token = :tok"
                            ), {"tok": r["token"]})
                            _rpdb.commit()
                            continue

                        _fire_tier, _fire_weekly = approval_reminder_decision(
                            hours_until_gig=_hours_until_gig,
                            tier_sent=int(r["tier_sent"] or 0),
                            created_at=r["created_at"],
                            last_weekly_at=r["last_weekly_at"],
                            now_utc=_utcnow_naive(),
                        )
                        if not _fire_tier and not _fire_weekly:
                            continue  # Nothing due.

                        # Verify the pending slot actually still exists.
                        # Stale token cleanup — if the slot was cancelled or
                        # re-opened by another path, delete the token so we
                        # stop scanning it.
                        _slot = _rpdb.execute(_rp_text("""
                            SELECT id, slot_number, start_time, end_time
                            FROM gig_slots
                            WHERE gig_id = :gid AND artist_id = :aid AND status = 'pending_venue_approval'
                            LIMIT 1
                        """), {"gid": r["gig_id"], "aid": r["artist_id"]}).mappings().first()
                        if not _slot:
                            _rpdb.execute(_rp_text(
                                "DELETE FROM pending_approval_tokens WHERE token = :tok"
                            ), {"tok": r["token"]})
                            _rpdb.commit()
                            continue

                        # Send the reminder — reuses the existing approval-
                        # request template so the venue sees the same
                        # Approve / Decline links with the same token.
                        try:
                            from backend.services.email_dispatch import send_approval_request_emails
                            _details = _rpdb.execute(_rp_text("""
                                SELECT g.id, g.date, g.title, g.start_time, g.end_time, g.pay, g.notes,
                                       g.artist_type, g.venue_id, g.artist_id,
                                       v.venue_name, v.user_id as venue_user_id,
                                       a.name as artist_name, a.user_id as artist_user_id
                                FROM gigs g
                                JOIN venues v ON g.venue_id = v.id
                                JOIN artists a ON a.id = :aid
                                WHERE g.id = :gid
                            """), {"gid": r["gig_id"], "aid": r["artist_id"]}).mappings().first()
                            if _details:
                                _slot_info = f"Slot {_slot['slot_number']}: {_slot['start_time']} – {_slot['end_time']}"
                                send_approval_request_emails(
                                    _rpdb, dict(_details), r["artist_id"],
                                    slot_info=_slot_info, is_reminder=True,
                                    is_weekly_reminder=_fire_weekly
                                )
                        except Exception as _re:
                            logger.warning(f"[APPROVAL_REMINDER] send failed gig={r['gig_id']}: {_re}")
                            # Don't advance tier_sent on failure — retry next tick.
                            continue

                        if _fire_weekly:
                            # Weekly nudges don't touch reminder_tier_sent —
                            # the countdown ladder still gets its full 3d/2d/1d
                            # run once the gig comes inside 72h.
                            _rpdb.execute(_rp_text(
                                "UPDATE pending_approval_tokens SET last_weekly_reminder_at = :n WHERE token = :tok"
                            ), {"n": _utcnow_naive().strftime("%Y-%m-%d %H:%M:%S"), "tok": r["token"]})
                        else:
                            _rpdb.execute(_rp_text(
                                "UPDATE pending_approval_tokens SET reminder_tier_sent = :t WHERE token = :tok"
                            ), {"t": _fire_tier, "tok": r["token"]})
                        _rpdb.commit()
                        sent_count += 1
                        logger.info(
                            f"[APPROVAL_REMINDER] gig={r['gig_id']} artist={r['artist_id']} — "
                            f"tier {_fire_tier} reminder sent "
                            f"(gig starts in {_hours_until_gig:.1f}h)"
                        )
                    except Exception as _row_e:
                        logger.warning(f"[APPROVAL_REMINDER] row error gig={r.get('gig_id')}: {_row_e}")
                        try: _rpdb.rollback()
                        except Exception: pass
                if sent_count:
                    logger.info(f"[APPROVAL_REMINDER] processed {sent_count} reminder(s) this tick")
            finally:
                _rpdb.close()
        _run(_remind_pending_venue_approvals, "remind_pending_venue_approvals")

        # 2026-11-20: the forgotten-draft backstop. The owner: *"also think
        # about alerting venue user if they forget they put gigs draft and
        # never published"*.
        #
        # Safe on an hourly tick: the sender claims
        # `draft_unpublished_<ISO week>` per venue through
        # `_claim_once`, an atomic INSERT on gig_email_log's UNIQUE key, so
        # a venue gets at most one of these a week however often this runs.
        # It only emails when a draft is inside the 4-week blast window,
        # i.e. when publishing late has started to cost reach.
        def _remind_unpublished_drafts():
            from backend.payout_scheduler import remind_unpublished_drafts
            n = remind_unpublished_drafts(conn)
            if n:
                logger.info(f"[SCHED] draft reminders sent to {n} venue(s)")
        _run(_remind_unpublished_drafts, "remind_unpublished_drafts")

        # 2026-12-23: the PRO license expiry reminder the owner asked for
        # alongside the venue's own added licenses. Safe on an hourly tick
        # -- every notice is claimed by an atomic INSERT on
        # `pro_license_alerts`' UNIQUE (license, expiration date, tier)
        # before anything is sent, so each of the three fires once per
        # renewal cycle however often this runs. The per-row `Remind Me`
        # tick box is the venue's own switch and is read in the query.
        def _remind_expiring_pro_licenses():
            from backend.payout_scheduler import remind_expiring_pro_licenses
            n = remind_expiring_pro_licenses(conn)
            if n:
                logger.info(f"[SCHED] PRO license reminders sent to {n} venue(s)")
        _run(_remind_expiring_pro_licenses, "remind_expiring_pro_licenses")

        # An unsent PICK used to get its own reminder here. It does not any
        # more (2026-12-06): `venue_digest`'s gap list already renders
        # "Picked, offer never sent" off the identical predicate on the
        # weekly beat, so this was a second sender for one fact, and its
        # claim key moved -- see the tombstone in `payout_scheduler`.

        # is preserved. Runs once per tick; idempotent (rows already
        # cleared are skipped by the WHERE flyer_path IS NOT NULL guard).
        def _prune_ext_flyers():
            import pathlib
            _FLYER_ROOT = pathlib.Path("/opt/gigsfill/uploads/ext_flyers")
            rows = cursor.execute("""
                SELECT id, artist_id, flyer_path
                  FROM artist_external_gigs
                 WHERE flyer_path IS NOT NULL
                   AND date < date('now', '-30 days')   -- clock-ok: a
                   -- thirty-day retention window. The 5-8 hour UTC skew
                   -- deletes a flyer at 30 days and a few hours instead
                   -- of 30 days, which nothing depends on; and these are
                   -- `artist_external_gigs` rows, which carry a state
                   -- rather than a venue_id anyway.
            """).fetchall()
            for row in rows:
                rel = row[2]
                if not rel:
                    continue
                p = _FLYER_ROOT / rel
                if p.exists():
                    try: p.unlink()
                    except Exception as e:
                        logger.warning(f"[SCHED] ext-flyer unlink failed for {p}: {e}")
                cursor.execute(
                    "UPDATE artist_external_gigs SET flyer_path=NULL, flyer_uploaded_at=NULL WHERE id=?",
                    (row[0],)
                )
            if rows:
                logger.info(f"[SCHED] pruned {len(rows)} external-gig flyer(s) older than 30 days")
        _run(_prune_ext_flyers, "prune_ext_gig_flyers")

    except Exception as e:
        logger.error(f"[SCHED] Fatal error in run_scheduled_emails: {e}", exc_info=True)
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

    # Waitlist expiry is now handled directly in _scheduler_loop every 10 minutes


# WAL size threshold: checkpoint when file exceeds this (bytes)
_WAL_CHECKPOINT_THRESHOLD_BYTES = 10 * 1024 * 1024  # 10 MB

def _run_started_gig_waitlist_cleanup():
    """Delete waitlist + waitlist_offered rows for gigs that have started.

    Keeps the DB clean -- no point holding waitlist data once a gig is
    underway. The hard part is "has it started", and this got it wrong in
    BOTH columns until 2026-11-30, while DELETEing:

      * `date < date('now', 'localtime')` -- `localtime` is UTC on this
        droplet, so from about 4pm Pacific the UTC date has rolled over
        and a gig dated TONIGHT, which has not happened, satisfied it.
        Its live waitlist was deleted, offers included.
      * `start_time <= time('now', 'localtime')` compared a venue-local
        clock time against a UTC one, a flat 5-8 hour error every hour of
        every day: a 19:00 set read as started at about 11am local.

    So this ran every pass, destructively, on a clock no venue keeps. The
    rows span every venue, so there is no single date to bind (CLAUDE.md,
    `venue_clock`): widen the SQL bound by a day, then decide each gig
    against ITS OWN venue's wall clock and delete by id. A widened bound
    on its own would be worse than the bug -- it would delete a day
    further back.
    """
    try:
        from backend.services.venue_clock import VenueClock, utc_ceiling
        conn = _raw_db_conn()
        # Over-inclusive on purpose; narrowed row by row below.
        rows = conn.execute(
            """SELECT g.id, g.date, g.start_time, g.venue_id,
                      v.timezone, v.state
                 FROM gigs g LEFT JOIN venues v ON v.id = g.venue_id
                WHERE g.date <= ?""",
            (utc_ceiling(0),)         # tomorrow-UTC: the widened ceiling
        ).fetchall()

        clock = VenueClock(conn=conn)
        started = []
        for r in rows:
            gid, gdate, gstart = r[0], str(r[1] or "")[:10], r[2]
            if not gdate:
                continue
            try:
                today = clock.today(r[3]).isoformat() if r[3] is not None \
                    else None
            except Exception:
                today = None
            if today is None:
                continue              # unresolvable: leave it alone
            if gdate < today:
                started.append(gid)
            elif gdate == today and gstart:
                # Tonight: compare against this venue's own wall clock,
                # not the droplet's.
                if str(gstart)[:5] <= clock.wall_time(r[3]):
                    started.append(gid)

        deleted = deleted2 = 0
        if started:
            marks = ",".join("?" * len(started))
            # A PICK outlives this sweep, while the night went UNFILLED --
            # see the longer note in `process_waitlist_expirations`. The
            # pick is the venue's record of what they had arranged, and
            # `_prune_expired_unbooked_gigs` removes it with the gig two
            # days later; dying at the gig's start left a gap in between
            # where the night was on the calendar with nothing on it.
            deleted = conn.execute(
                f"""DELETE FROM gig_waitlist
                     WHERE gig_id IN ({marks})
                       AND NOT (
                             picked_slot_id IS NOT NULL
                         AND NOT EXISTS (
                               SELECT 1 FROM gig_slots gs
                                WHERE gs.gig_id = gig_waitlist.gig_id
                                  AND gs.status IN ('booked', 'pending_contract',
                                                    'awaiting_venue_contract',
                                                    'pending_venue_approval'))
                       )""",
                started).rowcount
            # `waitlist_offered` carries no pick -- it is the token row for
            # an offer that WAS sent -- so it is swept as before.
            deleted2 = conn.execute(
                f"DELETE FROM waitlist_offered WHERE gig_id IN ({marks})",
                started).rowcount
        conn.commit()
        conn.close()
        if deleted or deleted2:
            logger.info(f"[WAITLIST-CLEANUP] Removed {deleted} waitlist + {deleted2} offered rows for started gigs")
    except Exception as e:
        logger.warning(f"_run_started_gig_waitlist_cleanup error: {e}")


def _run_wal_checkpoint(force: bool = False):
    """Truncate the WAL file when it exceeds threshold (or when force=True).
    TRUNCATE mode: resets WAL to zero bytes after all readers finish — keeps file small.
    Runs after every scheduler pass so the WAL never grows unchecked under load.
    """
    try:
        wal_path = str(DB_PATH) + "-wal"
        import os as _os
        wal_size = _os.path.getsize(wal_path) if _os.path.exists(wal_path) else 0
        if not force and wal_size < _WAL_CHECKPOINT_THRESHOLD_BYTES:
            logger.debug(f"WAL checkpoint skipped — {wal_size/1024:.0f} KB (below {_WAL_CHECKPOINT_THRESHOLD_BYTES//1024//1024} MB threshold)")
            return
        conn = _raw_db_conn()
        result = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        conn.close()
        # result = (busy, log, checkpointed)
        logger.info(f"WAL checkpoint: {wal_size/1024:.0f} KB → truncated (log={result[1]}, checkpointed={result[2]})")
    except Exception as e:
        logger.warning(f"WAL checkpoint failed: {e}")


def _run_audit_table_prune():
    """Audit fix (May 2026 part 9): keep ledger/audit-style tables from growing
    unbounded over time. Tables we sweep:
      - stripe_webhook_events: 90 days
      - pending_approval_tokens: 30 days
      - admin_audit_log: 365 days (long retention, but not infinite)
      - gig_email_log: 180 days
    None of these are read for current-state decisions past their window — they
    exist for forensic / replay-debug. Past their TTL they're just bloat.
    """
    try:
        conn = _raw_db_conn()
        try:
            _prunes = [
                ("stripe_webhook_events", "received_at", 90),
                ("pending_approval_tokens", "created_at", 30),
                ("gig_email_log", "sent_at", 180),
                # Every outbound message (2026-11-13). A year, matching
                # admin_audit_log: this is the record of what the platform
                # told people, which is the same class of question.
                ("email_log", "sent_at", 365),
                ("admin_audit_log", "created_at", 365),
            ]
            for tbl, col, days in _prunes:
                try:
                    cur = conn.execute(
                        f"DELETE FROM {tbl} WHERE {col} <= datetime('now', '-{days} days')"
                    )
                    try:
                        rc = cur.rowcount or 0
                    except Exception:
                        rc = 0
                    if rc:
                        logger.info(f"[PRUNE] {tbl}: deleted {rc} row(s) older than {days}d")
                except Exception as _pe:
                    # Table may not exist on a given deployment — log and keep going
                    logger.debug(f"[PRUNE] {tbl} skipped: {_pe}")
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"Audit-table prune failed: {e}")


def _run_contract_hold_cleanup():
    """Release gigs stuck in pending_contract/awaiting_venue_contract past their 48h hold expiry."""
    try:
        from backend.db import SessionLocal as _SL
        _db = _SL()
        try:
            # Audit fix (May 2026 part 2): the HTTP endpoint is now admin-
            # gated. The scheduler bypasses that by calling the underlying
            # implementation directly with a raw DB session.
            from backend.routes.contracts import _cleanup_expired_holds_impl
            result = _cleanup_expired_holds_impl(_db)
            # FIX (May 2026): cleanup_expired_holds() returns {"released_count": N, "released_gig_ids": [...]}
            # Previously this read result.get("released", 0) which always returned 0,
            # so the log said "released 0" even when N > 0.
            released = result.get("released_count", 0) if isinstance(result, dict) else 0
            if released:
                logger.info(f"Contract hold cleanup: released {released} expired hold(s)")
        finally:
            _db.close()
    except Exception as e:
        logger.warning(f"Contract hold cleanup error: {e}")


def _scheduler_loop():
    """Background loop — email blasts every hour, waitlist expiry every 10 minutes,
    bounce-inbox poll every 30 minutes when enabled."""
    last_email_run = 0
    last_bounce_run = 0
    last_connect_audit = 0
    while True:
        now = time.time()

        # Waitlist expiry: check every 10 minutes so 2-hour windows advance promptly
        try:
            process_waitlist_expirations()
        except Exception as e:
            logger.error(f"Waitlist expiry check error: {e}")

        # Who pays the artist tonight, and reconciling a gig whose venue
        # changed its mind during the day. Every loop (10 min) because the
        # rule is that a venue may switch right up to the moment a gig
        # ends -- a sweep on a slower clock would settle gigs against a
        # mode that was already stale. Both are cheap: one indexed query
        # each, and the reminder is deduped by a UNIQUE gig_id.
        try:
            from backend.db import SessionLocal as _SL
            from backend.services import billing_mode as _bm
            _bdb = _SL()
            try:
                _bm.send_day_of_payment_reminders(_bdb)
                _bm.reconcile_ended_self_pay_gigs(_bdb)
            finally:
                _bdb.close()
        except Exception as e:
            logger.error(f"Billing-mode sweep error: {e}")

        # Bounce inbox poll: every 30 minutes when bounce_check_enabled. No-op
        # when disabled — the function reads the flag itself and returns fast.
        if now - last_bounce_run >= 1800:
            try:
                process_bounce_inbox()
            except Exception as e:
                logger.error(f"Bounce inbox poll error: {e}")
            last_bounce_run = time.time()

        # Periodic operational health checks — disk space, stuck payouts,
        # stale digest queue, scheduler heartbeat. Each check self-records
        # into system_alerts and auto-clears when the condition resolves.
        # Runs every loop iteration (cheap — all indexed queries + one
        # shutil.disk_usage call).
        try:
            from backend.services.system_alerts import run_periodic_health_checks
            run_periodic_health_checks()
        except Exception as e:
            logger.error(f"Periodic health check error: {e}")

        # Hold-offer advancement: send 12h reminders, expire 24h offers,
        # roll to next artist on the waitlist. Runs every 10 min so a
        # 24h offer expires within 10 min of its window — the artist
        # gets the reminder ~12h after creation and the venue's hold
        # advances within 10 min of expiry.
        try:
            from backend.services.gig_hold import process_hold_offers
            from backend.db import SessionLocal as _HSL
            _hdb = _HSL()
            try:
                process_hold_offers(_hdb)
            finally:
                _hdb.close()
        except Exception as e:
            logger.error(f"Hold-offer advancement error: {e}")

        # Daily Stripe Connect account audit + dispute reconciliation.
        # Hits the Stripe API once per artist — 1000 artists ≈ 10 seconds
        # at Stripe's 100/sec read limit. Daily cadence is fine; bumping
        # to hourly would still be safe at < 50K artists. Catches account
        # restrictions / verification holds / disputes that webhooks
        # could miss during a delivery outage.
        if now - last_connect_audit >= 86400:
            try:
                from backend.services.connect_health import (
                    audit_all_accounts, reconcile_recent_disputes,
                )
                audit_all_accounts()
                reconcile_recent_disputes()
            except Exception as e:
                logger.error(f"Connect-health audit error: {e}")
            last_connect_audit = time.time()

        # Weekly admin digest — Mondays at 6 AM platform local time.
        # Guard via platform_settings.last_weekly_admin_digest so the
        # send is durable across scheduler restarts (we don't want to
        # re-send on every reboot during the window). The send itself
        # is fast (one query bundle + one SMTP); the dispatch is gated
        # so it fires at most once per calendar week.
        try:
            from datetime import datetime as _dt
            from zoneinfo import ZoneInfo as _Zi
            import sqlite3 as _sq
            _now_dt = _dt.now(_Zi("UTC")).replace(tzinfo=None)
            # Read platform tz; fall back to UTC
            _c = _sq.connect(str(__import__('backend.db', fromlist=['DB_PATH']).DB_PATH))
            try:
                _tz_row = _c.execute(
                    "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
                ).fetchone()
                _tz = _Zi(_tz_row[0]) if _tz_row and _tz_row[0] else _Zi("UTC")
                _local = _now_dt.replace(tzinfo=_Zi("UTC")).astimezone(_tz)
                # Monday=0 in Python, fire when local hour == 9
                if _local.weekday() == 0 and _local.hour == 6:
                    _last = _c.execute(
                        "SELECT setting_value FROM platform_settings "
                        "WHERE setting_key='last_weekly_admin_digest'"
                    ).fetchone()
                    _last_iso = _last[0] if _last and _last[0] else None
                    _should = True
                    if _last_iso:
                        try:
                            _last_dt = _dt.fromisoformat(_last_iso)
                            _should = (_now_dt - _last_dt).total_seconds() > 6 * 86400
                        except Exception:
                            pass
                    if _should:
                        from backend.services.connect_health import send_weekly_admin_digest
                        send_weekly_admin_digest()
                        _c.execute(
                            "INSERT INTO platform_settings (setting_key, setting_value) "
                            "VALUES ('last_weekly_admin_digest', ?) "
                            "ON CONFLICT(setting_key) DO UPDATE SET setting_value=?",
                            (_now_dt.isoformat(), _now_dt.isoformat()),
                        )
                        _c.commit()
            finally:
                _c.close()
        except Exception as e:
            logger.error(f"Weekly admin digest error: {e}")

        # Self-pay billing — once per calendar day. The job itself decides
        # whether today is the billing day (it builds invoices only then),
        # but it runs daily regardless because a failed invoice retries on
        # its own schedule and must not have to wait for the 1st of next
        # month. The stamp is a date string, so a scheduler restart inside
        # the same day cannot double-run it; the unique index on
        # (venue_id, period) means even that would be harmless.
        try:
            from datetime import date as _spd
            from sqlalchemy import text
            from backend.db import SessionLocal as _SPSL
            from backend.services.self_pay_billing import run_billing as _run_billing
            _spdb = _SPSL()
            try:
                _today = _spd.today().isoformat()
                _stamp = _spdb.execute(text(
                    "SELECT setting_value FROM platform_settings "
                    "WHERE setting_key = 'self_pay_billing_last_run'")).scalar()
                if _stamp != _today:
                    _res = _run_billing(_spdb)
                    _spdb.execute(text(
                        "INSERT INTO platform_settings (setting_key, setting_value) "
                        "VALUES ('self_pay_billing_last_run', :d) "
                        "ON CONFLICT(setting_key) DO UPDATE SET setting_value = :d"),
                        {"d": _today})
                    _spdb.commit()
                    if _res.get("built") or _res.get("charged"):
                        logger.info("[SelfPayBilling] daily run: %d built, %d charged",
                                    len(_res.get("built") or []),
                                    len(_res.get("charged") or []))
            finally:
                _spdb.close()
        except Exception as e:
            logger.error(f"Self-pay billing error: {e}")

        # Daily traffic digest — 7am local. Same shape as the weekly one
        # above: a stamp in platform_settings makes it idempotent across
        # restarts, so a redeploy inside the hour can't send it twice.
        try:
            from datetime import datetime as _dt2
            from zoneinfo import ZoneInfo as _Zi2
            import sqlite3 as _sq2
            _dbp = str(__import__('backend.db', fromlist=['DB_PATH']).DB_PATH)
            _now2 = _dt2.utcnow()
            _c2 = _sq2.connect(_dbp)
            try:
                _tzr = _c2.execute(
                    "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
                ).fetchone()
                _tz2 = _Zi2(_tzr[0]) if _tzr and _tzr[0] else _Zi2("UTC")
                _loc2 = _now2.replace(tzinfo=_Zi2("UTC")).astimezone(_tz2)
                if _loc2.hour == 7:
                    _lastr = _c2.execute(
                        "SELECT setting_value FROM platform_settings "
                        "WHERE setting_key='last_daily_digest'").fetchone()
                    _send = True
                    if _lastr and _lastr[0]:
                        try:
                            _send = (_now2 - _dt2.fromisoformat(_lastr[0])).total_seconds() > 20 * 3600
                        except Exception:
                            pass
                    if _send:
                        from backend.services.daily_digest import send_daily_digest
                        _status = send_daily_digest(_dbp)
                        logger.info(f"[DIGEST] {_status}")
                        _c2.execute(
                            "INSERT INTO platform_settings (setting_key, setting_value) "
                            "VALUES ('last_daily_digest', ?) "
                            "ON CONFLICT(setting_key) DO UPDATE SET setting_value=?",
                            (_now2.isoformat(), _now2.isoformat()))
                        _c2.commit()
            finally:
                _c2.close()
        except Exception as e:
            logger.error(f"Daily digest error: {e}")

        # Admin "demo starts soon" nudge — on the 10-minute loop, NOT in the
        # hourly run below. An hourly cadence cannot put an email 30 minutes
        # ahead of anything: the run an hour out is too early and the next
        # one is at or past the start.
        try:
            import sqlite3 as _s3
            from backend.db import DB_PATH as _DBP
            _mc = _s3.connect(str(_DBP), timeout=15)
            _mc.row_factory = _s3.Row
            try:
                from backend.routes.demo_requests import send_admin_imminent_demo_reminders
                _n = send_admin_imminent_demo_reminders(_mc.cursor())
                if _n:
                    logger.info(f"[SCHED] admin imminent demo reminders sent: {_n}")
            finally:
                _mc.close()
        except Exception as e:
            logger.error(f"admin imminent demo reminder error: {e}")

        # Full email blast run: once per hour
        if now - last_email_run >= 3600:
            try:
                run_scheduled_emails()
            except Exception as e:
                logger.error(f"Scheduler loop error: {e}")
            _run_contract_hold_cleanup()
            _run_started_gig_waitlist_cleanup()
            _run_wal_checkpoint()
            _run_audit_table_prune()
            last_email_run = time.time()

        time.sleep(600)  # check every 10 minutes


_scheduler_started = False

def start_scheduler():
    """Start the background scheduler thread.

    Should be called exactly once per process. Uses a process-level guard
    (_scheduler_started) to prevent accidental double-starts within the same
    Python process.

    Architectural note: this used to use a fcntl file lock at
    /tmp/gigsfill_scheduler.lock to coordinate across multiple uvicorn workers.
    That lock had a race condition (file truncation on `open(path, 'w')` could
    confuse the stale-lock detection, letting two workers both think they
    owned the lock — which produced duplicate emails). The fix was structural:
    the scheduler now runs only inside the dedicated `gigsfill-scheduler`
    systemd service, which is a single process, so no cross-process lock is
    needed. The API service (uvicorn workers) does NOT start the scheduler —
    that path is gated by GIGSFILL_RUN_SCHEDULERS in backend/main.py.
    """
    global _scheduler_started
    if _scheduler_started:
        logger.warning("start_scheduler called twice in the same process — ignoring")
        return

    _scheduler_started = True
    thread = threading.Thread(target=_scheduler_loop, daemon=True, name="EmailScheduler")
    thread.start()
    print("✅ Email notification scheduler started (runs every hour)", flush=True)
    logger.info("✅ Email notification scheduler started (runs every hour)")


# ─────────────────────────────────────────────────────────────────────────────
# Part 10p Phase 3: Async bounce detection (IMAP DSN polling)
# ─────────────────────────────────────────────────────────────────────────────
# Synchronous SMTP refusals (mailbox unknown at submit time) are caught in
# routes/me.py:invite_artists_multi_venue. But many bounces are asynchronous —
# the recipient's MX accepts the message, then the destination MTA rejects it
# and a Delivery Status Notification (DSN) gets sent back to the envelope
# sender. This function polls the platform email inbox via IMAP, reads UNSEEN
# DSN messages, extracts the failed recipient, and marks any matching
# artist_invitations rows status='bounced'.
#
# Settings (in platform_settings):
#   bounce_check_enabled       — 'true' to run; 'false' (default) to skip
#   bounce_check_imap_server   — required when enabled
#   bounce_check_imap_port     — defaults to 993 (IMAP SSL)
#   bounce_check_imap_username — defaults to platform_email
#   bounce_check_imap_password — defaults to platform_email_password
#   bounce_check_last_run_at   — timestamp written by the scheduler
#   bounce_check_last_result   — summary written by the scheduler
#
# Cadence: every 30 minutes from the main scheduler loop.

def _bounce_check_settings(cursor):
    """Read bounce-check settings from platform_settings. The credentials
    source (bounce_check_source) picks which mailbox's username + password
    to use for IMAP login:
        'platform' (default) — reuse platform_email + platform_email_password
        'support'            — reuse support_email + support_email_password
        'custom'             — read bounce_check_imap_username + _password
    Legacy fallback: when no source is set and the bounce_check_imap_*
    fields are blank, treat as 'platform' (matches the pre-source behavior).
    """
    cursor.execute(
        "SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ("
        "'bounce_check_enabled','bounce_check_imap_server','bounce_check_imap_port',"
        "'bounce_check_imap_username','bounce_check_imap_password','bounce_check_source',"
        "'platform_email','platform_email_password',"
        "'support_email','support_email_password')"
    )
    s = {r[0]: r[1] for r in cursor.fetchall()}
    enabled = str(s.get('bounce_check_enabled') or 'false').lower() in ('true', '1', 'yes')
    source = (s.get('bounce_check_source') or 'platform').strip().lower()
    if source == 'support':
        username = (s.get('support_email') or '').strip()
        password = (s.get('support_email_password') or '').strip()
    elif source == 'custom':
        username = (s.get('bounce_check_imap_username') or '').strip()
        password = (s.get('bounce_check_imap_password') or '').strip()
    else:  # 'platform' or anything unrecognized
        username = (s.get('platform_email') or '').strip()
        password = (s.get('platform_email_password') or '').strip()
    # Legacy compatibility: if source was unset AND the custom fields had
    # values, the pre-source code path used those — keep matching that
    # behavior so existing deployments don't suddenly switch creds.
    if not s.get('bounce_check_source'):
        legacy_user = (s.get('bounce_check_imap_username') or '').strip()
        legacy_pass = (s.get('bounce_check_imap_password') or '').strip()
        if legacy_user:
            username = legacy_user
        if legacy_pass:  # IMAP needs a real password: reading a mailbox is not sending.
            password = legacy_pass
    return {
        "enabled": enabled,
        "server": (s.get('bounce_check_imap_server') or '').strip(),
        "port": int((s.get('bounce_check_imap_port') or '993').strip() or 993),
        "username": username,
        "password": password,
    }


def _save_bounce_check_result(cursor, summary):
    """Write last_run_at + last_result so the admin UI can show 'last polled X minutes ago'.

    Uses UPDATE-then-INSERT-then-UPDATE pattern so two concurrent calls don't
    both hit INSERT and crash on the setting_key UNIQUE constraint (mirrors the
    same pattern in admin.py:update_settings). The keys are seeded at startup
    in db.py:default_settings so the INSERT path is rarely hit in practice.
    """
    from datetime import datetime as _dt, timezone as _tz
    now = _dt.now(_tz.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for key, val in [('bounce_check_last_run_at', now), ('bounce_check_last_result', summary)]:
        cursor.execute(
            "UPDATE platform_settings SET setting_value = ? WHERE setting_key = ?",
            (val, key),
        )
        if cursor.rowcount == 0:
            try:
                cursor.execute(
                    "INSERT INTO platform_settings (setting_key, setting_value) VALUES (?, ?)",
                    (key, val),
                )
            except Exception:
                # Race-loser: another concurrent run-now beat us to the INSERT.
                # Convert to an UPDATE so the result is still recorded.
                cursor.execute(
                    "UPDATE platform_settings SET setting_value = ? WHERE setting_key = ?",
                    (val, key),
                )


def _parse_dsn_failed_recipients(raw_message_bytes):
    """Return a list of (email_address, diagnostic) tuples extracted from a DSN
    message, or [] if not a parseable DSN. Handles the standard RFC 3464 layout
    (multipart/report with message/delivery-status part) and several common
    non-standard formats from Gmail/Outlook/Postfix MAILER-DAEMON.
    """
    import email as _email
    import re
    msg = _email.message_from_bytes(raw_message_bytes)
    results = []

    # Standard: walk for message/delivery-status part. message/delivery-status is
    # itself a message/* container — get_payload(decode=True) returns None for it.
    # Use as_bytes() to grab the raw subpart text, then parse the blank-line-
    # separated per-recipient blocks per RFC 3464.
    for part in msg.walk():
        ctype = (part.get_content_type() or '').lower()
        if ctype != 'message/delivery-status':
            continue
        # Two ways to get the inner text:
        #   1) part.as_bytes() includes the outer Content-Type header — strip it
        #   2) iterate part.get_payload() (a list of Message objects) and read
        #      each one's headers as a Message. This is the cleaner path.
        try:
            inner_messages = part.get_payload()  # list of Message objects
        except Exception:
            inner_messages = []
        if isinstance(inner_messages, list):
            # First Message is the per-message status; rest are per-recipient.
            for sub in inner_messages[1:]:
                try:
                    recipient = sub.get('Final-Recipient', '') or sub.get('Original-Recipient', '')
                    action    = (sub.get('Action', '') or '').strip().lower()
                    diag      = sub.get('Diagnostic-Code', '') or sub.get('Status', '')
                except Exception:
                    continue
                if action not in ('failed', 'failure'):
                    continue
                # Final-Recipient: rfc822; addr@example.com — strip the type prefix
                m = re.search(r';\s*(\S+)', recipient or '')
                if not m:
                    continue
                addr = m.group(1).strip().strip('<>').lower()
                addr = re.split(r'[\s,;]', addr)[0]
                if '@' not in addr:
                    continue
                # Diagnostic-Code: smtp; 550 ... — keep the readable tail
                diag_text = re.sub(r'^\s*\w+\s*;\s*', '', str(diag or '').strip())[:240] or 'Delivery failed (DSN reported)'
                results.append((addr, diag_text))
        if not results:
            # Fallback: regex the raw as_string() in case get_payload() didn't
            # parse cleanly (some senders produce malformed DSNs).
            try:
                text = part.as_string()
            except Exception:
                text = ''
            blocks = re.split(r'\r?\n\r?\n', text)
            for block in blocks[1:]:
                recip_match = re.search(r'Final-Recipient:\s*(?:rfc822|x400)?\s*;\s*(\S+)', block, re.IGNORECASE)
                action_match = re.search(r'Action:\s*(\S+)', block, re.IGNORECASE)
                diag_match  = re.search(r'Diagnostic-Code:\s*(?:smtp;\s*)?(.+)', block, re.IGNORECASE)
                if recip_match and action_match and action_match.group(1).lower() in ('failed', 'failure'):
                    addr = recip_match.group(1).strip().strip('<>').lower()
                    addr = re.split(r'[\s,;]', addr)[0]
                    diag = (diag_match.group(1).strip()[:240] if diag_match else 'Delivery failed (DSN reported)')
                    if '@' in addr:
                        results.append((addr, diag))
        if results:
            return results

    # Fallback: scan the body text for common phrases — handles non-standard
    # MAILER-DAEMON formats that don't include a delivery-status part.
    # IMPORTANT: also filter out the message's own sender/return-path addresses
    # so a quoted-back "From: us@gigsfill.com" in the DSN body doesn't get
    # marked as a failed recipient. The platform_email + several common
    # provider sender patterns are always excluded.
    if not results:
        body_text = ''
        for part in msg.walk():
            ctype = (part.get_content_type() or '').lower()
            if ctype in ('text/plain', 'text/html'):
                try:
                    payload = part.get_payload(decode=True) or b''
                    body_text += payload.decode('utf-8', errors='replace') + '\n'
                except Exception:
                    pass

        # Build an exclusion set: the message's own From/Reply-To/Return-Path
        # headers (so we never mark ourselves as bounced) plus boilerplate
        # daemon addresses.
        exclude = set()
        for hdr in ('From', 'Reply-To', 'Return-Path', 'Sender', 'Errors-To'):
            v = msg.get(hdr) or ''
            for m in re.finditer(r'[\w.+\-]+@[\w.\-]+', v):
                exclude.add(m.group(0).lower())
        # Daemon addresses that frequently appear in bounce bodies.
        exclude.update({'mailer-daemon@', 'postmaster@', 'noreply@', 'no-reply@'})

        def _is_excluded(addr):
            a = addr.lower()
            if a in exclude:
                return True
            # Prefix-only entries (e.g. "mailer-daemon@") match by startswith
            return any(p.endswith('@') and a.startswith(p) for p in exclude)

        # Multiple patterns to cover common bouncer formats:
        #   1. Code/keyword BEFORE address: "550 ... <addr@x>" (Gmail style)
        #   2. Same but for "user unknown / no such user" keywords
        #   3. Address in <> with parenthetical diagnostic
        #   4. Address BEFORE code: "<addr@x>: ... 550" (Postfix/Sendmail style)
        for pat in (
            r'(?:permanent failure|550|554)[\s\S]{0,80}?(?:<)?([\w.+\-]+@[\w.\-]+)(?:>)?',
            r'(?:Recipient address rejected|user unknown|no such user)[\s\S]{0,80}?([\w.+\-]+@[\w.\-]+)',
            r'<([\w.+\-]+@[\w.\-]+)>\s*\(.*?:\s*(.{1,200}?)[\.\n]',
            r'<([\w.+\-]+@[\w.\-]+)>:[\s\S]{0,200}?(?:550|554|user unknown|no such user|address rejected|mailbox unavailable|recipient does not exist)',
        ):
            for m in re.finditer(pat, body_text, re.IGNORECASE):
                addr = m.group(1).strip().lower()
                if _is_excluded(addr):
                    continue
                results.append((addr, 'Delivery permanently failed (parsed from bounce body)'))
        # De-dup
        seen = set(); deduped = []
        for a, d in results:
            if a not in seen and '@' in a:
                seen.add(a); deduped.append((a, d))
        results = deduped

    return results


def _is_dsn_message(msg_headers):
    """Heuristic — is this an UNSEEN message we should treat as a bounce?
    Looks at From, Subject, Content-Type. Avoids accidentally flagging
    legitimate user replies."""
    frm = (msg_headers.get('From') or '').lower()
    subj = (msg_headers.get('Subject') or '').lower()
    ctype = (msg_headers.get('Content-Type') or '').lower()
    if 'multipart/report' in ctype and 'delivery-status' in ctype:
        return True
    if any(k in frm for k in ('mailer-daemon', 'postmaster', 'mail delivery system', 'mail delivery subsystem')):
        return True
    if any(k in subj for k in (
        'undeliverable', 'undelivered mail', 'delivery status notification',
        'mail delivery failed', 'failure notice', 'returned mail',
        'delivery failure', 'message not delivered',
    )):
        return True
    return False


def process_bounce_inbox(conn=None):
    """One pass over the bounce inbox. Safe to run repeatedly. No-op when
    bounce_check_enabled is false.

    Returns a dict {scanned, bounced, errors, skipped} for logging / admin UI.
    """
    import imaplib
    from email.parser import BytesParser
    from email.policy import default as _default_policy

    own_conn = conn is None
    if own_conn:
        from backend.db import get_db_connection
        conn = get_db_connection()
    cursor = conn.cursor()

    summary = {"scanned": 0, "bounced": 0, "errors": 0, "skipped": 0, "reason": None}
    try:
        settings = _bounce_check_settings(cursor)
        if not settings["enabled"]:
            summary["reason"] = "disabled"
            return summary
        if not settings["server"] or not settings["username"] or not settings["password"]:  # IMAP needs a real password: reading a mailbox is not sending.
            summary["reason"] = "missing IMAP server/username/password — configure in Admin → Email Settings"
            _save_bounce_check_result(cursor, summary["reason"])
            conn.commit()
            return summary

        logger.info(f"[BOUNCE] Connecting to IMAP {settings['server']}:{settings['port']} as {settings['username']}")
        # Dual-path IMAP connect. Port 993 uses implicit SSL (IMAP4_SSL);
        # port 143 uses plain IMAP4 + STARTTLS. Both negotiate TLS before
        # the LOGIN command.
        #
        # 2026-07-26 note said 993 was firewalled outbound and 143+STARTTLS
        # was the only reachable path. That was specific to Bluehost's
        # shared IPs — imap.zoho.com:993 IS reachable from here (verified
        # 2026-09-22), while Zoho doesn't offer 143 at all. Outbound SMTP
        # (25/465/587) is genuinely blocked, but IMAP is not.
        _port = int(settings["port"])
        try:
            if _port == 143:
                M = imaplib.IMAP4(settings["server"], _port, timeout=15)
                M.starttls()
            else:
                M = imaplib.IMAP4_SSL(settings["server"], _port, timeout=15)
        except TypeError:
            # Older Python — no timeout kwarg
            import socket as _sock
            _sock.setdefaulttimeout(15)
            if _port == 143:
                M = imaplib.IMAP4(settings["server"], _port)
                M.starttls()
            else:
                M = imaplib.IMAP4_SSL(settings["server"], _port)

        try:
            M.login(settings["username"], settings["password"])
        except Exception as _le:
            summary["errors"] += 1
            summary["reason"] = f"IMAP login failed: {str(_le)[:160]}"
            _save_bounce_check_result(cursor, summary["reason"])
            conn.commit()
            try: M.logout()
            except Exception: pass
            return summary

        try:
            M.select("INBOX")
            # Only UNSEEN messages — once we mark them Seen they don't come back.
            typ, data = M.search(None, '(UNSEEN)')
            if typ != 'OK':
                summary["reason"] = f"IMAP SEARCH failed: {typ}"
                _save_bounce_check_result(cursor, summary["reason"])
                conn.commit()
                return summary
            ids = (data[0] or b'').split()
            logger.info(f"[BOUNCE] Found {len(ids)} unseen messages")

            for msg_id in ids:
                summary["scanned"] += 1
                try:
                    # Fetch headers first to filter cheaply
                    typ, hdr_data = M.fetch(msg_id, '(BODY.PEEK[HEADER])')
                    if typ != 'OK' or not hdr_data:
                        summary["skipped"] += 1
                        continue
                    raw_hdr = hdr_data[0][1] if isinstance(hdr_data[0], tuple) else hdr_data[0]
                    msg_headers = BytesParser(policy=_default_policy).parsebytes(raw_hdr)
                    if not _is_dsn_message(msg_headers):
                        summary["skipped"] += 1
                        # Leave non-DSN as UNSEEN so the human can still read it
                        continue

                    # Real DSN — fetch full body
                    typ, body_data = M.fetch(msg_id, '(BODY.PEEK[])')
                    if typ != 'OK' or not body_data:
                        summary["skipped"] += 1
                        continue
                    raw_full = body_data[0][1] if isinstance(body_data[0], tuple) else body_data[0]

                    recips = _parse_dsn_failed_recipients(raw_full)
                    if not recips:
                        # Couldn't parse — mark Seen but don't update any rows
                        M.store(msg_id, '+FLAGS', '\\Seen')
                        summary["skipped"] += 1
                        logger.info(f"[BOUNCE] msg_id={msg_id} parsed no failed recipients; marking Seen")
                        continue

                    # Update artist_invitations rows. Only touch rows sent in the
                    # last 30 days that are still in a "could-still-bounce" state.
                    matched_any = False
                    for addr, diag in recips:
                        # Only flip 'pending' rows to 'bounced'. Don't touch:
                        #   - signed_up / preferred_*: invitee already moved
                        #     forward — a late bounce of the original invite is
                        #     irrelevant and would corrupt the state machine
                        #   - declined / expired / already-bounced: terminal states
                        cursor.execute("""
                            SELECT id FROM artist_invitations
                            WHERE LOWER(invited_email) = LOWER(?)
                              AND status = 'pending'
                              AND sent_at > datetime('now', '-30 days')
                            ORDER BY id DESC
                        """, (addr,))
                        rows = cursor.fetchall()
                        if not rows:
                            continue
                        for r in rows:
                            cursor.execute("""
                                UPDATE artist_invitations
                                SET status = 'bounced',
                                    bounce_reason = ?
                                WHERE id = ?
                            """, (f"Async bounce: {diag}"[:480], r[0]))
                            summary["bounced"] += 1
                            matched_any = True
                            logger.info(f"[BOUNCE] Marked artist_invitations.id={r[0]} email={addr} bounced")
                    # Always mark Seen so we don't reprocess on next poll
                    M.store(msg_id, '+FLAGS', '\\Seen')
                    if not matched_any:
                        logger.info(f"[BOUNCE] DSN parsed but no matching pending invitation rows for: {[a for a,_ in recips]}")
                except Exception as _per_msg_e:
                    summary["errors"] += 1
                    logger.warning(f"[BOUNCE] error processing msg_id={msg_id}: {_per_msg_e}")
            conn.commit()
        finally:
            try: M.close()
            except Exception: pass
            try: M.logout()
            except Exception: pass

        result_summary = f"{summary['scanned']} scanned, {summary['bounced']} bounced, {summary['skipped']} skipped, {summary['errors']} errors"
        _save_bounce_check_result(cursor, result_summary)
        conn.commit()
        logger.info(f"[BOUNCE] Done — {result_summary}")
        return summary
    except Exception as e:
        # logger.warning (was .error) so we don't trigger the global
        # email-alert handler in main.py — the bounce poller failing is
        # ALREADY captured (a) inline in the Bounce Detection panel's
        # "Last poll: …" status line and (b) in Admin → DB / Logs →
        # Application Logs (filter Level: WARNING, search "BOUNCE").
        # Emailing the admin every 5 minutes when the IMAP host is mis-
        # configured drowned the inbox and the admin only needs to see
        # this on-demand, not pushed.
        logger.warning(f"[BOUNCE] Fatal error: {e}", exc_info=True)
        # Translate the raw stdlib exceptions into something the admin
        # can act on in the "Test & Poll Now" status line. The cryptic
        # "[Errno -2] Name or service not known" is the #1 source of
        # confusion — it just means the IMAP hostname couldn't be
        # resolved by DNS, usually a typo or wrong host.
        _msg = str(e)
        _hint = ""
        if "Errno -2" in _msg or "Name or service not known" in _msg or "nodename nor servname" in _msg:
            _hint = (
                "IMAP server hostname couldn't be resolved by DNS. "
                "Check the spelling — it should be the IMAP host for your "
                "mailbox (e.g. imap.gmail.com for Gmail, outlook.office365.com "
                "for Outlook 365). Most providers use the same domain as your "
                "SMTP server with 'smtp' replaced by 'imap'."
            )
        elif "Errno 111" in _msg or "Connection refused" in _msg:
            _hint = (
                "IMAP server refused the connection. Check the port (993 for "
                "IMAP SSL, the default) — if you've entered a different port "
                "the host probably isn't listening on it."
            )
        elif "timed out" in _msg.lower() or "timeout" in _msg.lower():
            _hint = (
                "IMAP server didn't respond in time. Check that the host is "
                "reachable from this server and that no firewall is blocking "
                "outbound traffic to port 993."
            )
        elif "auth" in _msg.lower() or "login" in _msg.lower() or "credentials" in _msg.lower():
            _hint = (
                "IMAP login was rejected. Verify the credentials source "
                "(Platform / Support / Custom) points at the right mailbox "
                "and the password is correct. For Gmail / Outlook 365 you "
                "must use an app-specific password, not your account password."
            )
        elif "SSL" in _msg or "ssl" in _msg or "certificate" in _msg.lower():
            _hint = (
                "TLS/SSL handshake failed. The IMAP host might not support "
                "implicit SSL on port 993, or the certificate is invalid. "
                "Confirm with your email provider's IMAP docs."
            )
        summary["reason"] = (
            (f"fatal: {_hint} (raw: {_msg[:160]})") if _hint
            else f"fatal: {_msg[:200]}"
        )
        try:
            _save_bounce_check_result(cursor, summary["reason"])
            conn.commit()
        except Exception:
            pass
        return summary
    finally:
        if own_conn:
            try: conn.close()
            except Exception: pass
