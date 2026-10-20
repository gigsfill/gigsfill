"""The morning email: what happened on GigsFill yesterday.

Built because the numbers were only ever seen when someone remembered to
open the Analytics tab. A visitor from a Facebook post who searched
Wenonah, found nothing and left was discovered days later by scrolling a
panel — by which point there was nothing to do about it.

**Only sends when something happened.** A daily email that says "0, 0, 0"
trains you to stop opening it, and then the one that matters goes unread
with the rest. A quiet day is simply silent.

What it reports, in the order it matters:

1. **Empty searches, by town.** Someone looked for live music in a named
   place and GigsFill had none. This is the most actionable line in the
   whole product and it belongs at the top.
2. **People who asked to be told** when their town is covered, and venues
   that raised a hand. Those are names, not numbers.
3. Visits, where from, and whether the trailer got watched.

Internal traffic — an admin browsing his own site — is excluded
throughout, the same as everywhere else.
"""

import logging
import sqlite3
from datetime import datetime, timedelta

logger = logging.getLogger("gigsfill.scheduler")

ADMIN_EMAIL_DEFAULT = "jcarta@gigsfill.com"


def _rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _one(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return (r[0] if r else 0) or 0


def gather(conn, since_hours=24):
    """Everything the digest reports, as plain data so it can be tested."""
    window = f"-{int(since_hours)} hours"
    # Every count in this digest is "people", so both exclusions belong in one
    # predicate rather than being remembered per query. `is_bot` is set at
    # ingest from the user-agent and the owning network (analytics.py), which
    # is the only thing that catches a crawler sending a normal browser
    # string -- and it catches this server's own headless browser checks,
    # which arrive from DigitalOcean and showed up as 30 of one morning's
    # 50 "visits" from Santa Clara. 2026-10-20.
    internal = "COALESCE(is_internal, 0) = 0 AND COALESCE(is_bot, 0) = 0"

    empty = _rows(conn, f"""
        SELECT COALESCE(NULLIF(city, ''), '(no town)') AS city, state, COUNT(*) AS n
        FROM public_activity
        WHERE event_type = 'empty_results' AND {internal}
          AND created_at > datetime('now', ?)
        GROUP BY LOWER(COALESCE(city, '')), LOWER(COALESCE(state, ''))
        ORDER BY n DESC LIMIT 12
    """, (window,))

    searched = _rows(conn, f"""
        SELECT COALESCE(NULLIF(city, ''), '(no town)') AS city, state, COUNT(*) AS n
        FROM public_activity
        WHERE event_type = 'city_search' AND {internal}
          AND created_at > datetime('now', ?)
        GROUP BY LOWER(COALESCE(city, '')), LOWER(COALESCE(state, ''))
        ORDER BY n DESC LIMIT 8
    """, (window,))

    places = _rows(conn, f"""
        SELECT geo_city AS city, geo_region AS state, COUNT(DISTINCT session_id) AS n
        FROM public_activity
        WHERE {internal} AND COALESCE(geo_city, '') != ''
          AND created_at > datetime('now', ?)
        GROUP BY LOWER(geo_city), LOWER(COALESCE(geo_region, ''))
        ORDER BY n DESC LIMIT 8
    """, (window,))

    def table_rows(table, sql, params=()):
        try:
            return _rows(conn, sql, params)
        except sqlite3.OperationalError:
            logger.info(f"[DIGEST] {table} not present yet; skipping that section")
            return []

    notify = table_rows("coverage_requests", """
        SELECT email, city, state, role FROM coverage_requests
        WHERE created_at > datetime('now', ?) ORDER BY created_at DESC LIMIT 20
    """, (window,))

    leads = table_rows("venue_prospects", """
        SELECT name, city, phone, email FROM venue_prospects
        WHERE source = 'inbound' AND created_at > datetime('now', ?)
        ORDER BY created_at DESC LIMIT 20
    """, (window,))

    return {
        "visits": _one(conn, f"""SELECT COUNT(DISTINCT session_id) FROM public_activity
                                 WHERE {internal} AND created_at > datetime('now', ?)""", (window,)),
        "events": _one(conn, f"""SELECT COUNT(*) FROM public_activity
                                 WHERE {internal} AND created_at > datetime('now', ?)""", (window,)),
        "empty_searches": empty,
        "searched": searched,
        "places": places,
        "notify": notify,
        "leads": leads,
        "trailer_starts": _one(conn, f"""SELECT COUNT(*) FROM public_activity
            WHERE event_type = 'trailer_play' AND {internal}
              AND created_at > datetime('now', ?)""", (window,)),
        "trailer_finished": _one(conn, f"""SELECT COUNT(*) FROM public_activity
            WHERE event_type = 'trailer_finished' AND {internal}
              AND created_at > datetime('now', ?)""", (window,)),
        "demo_requests": _one(conn, """SELECT COUNT(*) FROM demo_requests
            WHERE created_at > datetime('now', ?)""", (window,)),
    }


def has_anything(d):
    """True when the day is worth an email."""
    return bool(d["visits"] or d["notify"] or d["leads"] or d["demo_requests"])


def _stat(label, value, colour="#111827", note=""):
    """One stat per ROW, number first, then the label.

    Was a single-row four-column table with the number stacked over its label.
    When a mail client wrapped that row the pairs separated, and the eye read
    each label against the NEXT cell's number — a day with 30 visits and 1
    empty search rendered as "VISITS 1". Wrong numbers are worse than ugly
    ones, and a row per stat cannot come apart.

    The number sits in its own narrow column, right-aligned inside it, so the
    digits line up with each other (1 under 412) while every label still
    starts at the same x. Left-aligning the figures would stagger the labels
    by the width of the number.
    """
    dim = "#9ca3af" if not value else colour
    return (f'<tr>'
            f'<td width="52" style="padding:7px 12px 7px 0;border-bottom:1px solid #f0f1f4;'
            f'text-align:right;font-size:20px;font-weight:700;color:{dim};'
            f'white-space:nowrap;vertical-align:middle;">{value}</td>'
            f'<td style="padding:7px 0;border-bottom:1px solid #f0f1f4;'
            f'font-size:14px;color:#4b5563;vertical-align:middle;">{label}'
            + (f'<span style="color:#9ca3af;font-size:12px;"> · {note}</span>' if note else "")
            + f'</td></tr>')


def _section(title, colour, body, footnote=""):
    return (f'<div style="margin:24px 0 0;">'
            f'<div style="font-size:11px;letter-spacing:.07em;text-transform:uppercase;'
            f'color:{colour};font-weight:700;margin-bottom:8px;">{title}</div>'
            f'{body}'
            + (f'<div style="font-size:12px;color:#6b7280;margin-top:7px;line-height:1.5;">'
               f'{footnote}</div>' if footnote else "")
            + '</div>')


def _place(row):
    city = (row.get("city") or "").strip()
    state = (row.get("state") or "").strip()
    return f"{city}, {state.upper()}" if city and state else (city or state.upper() or "\u2014")


def build_html(d, site_url="https://gigsfill.com"):
    """The email. Light card in the house style, one stat per line.

    Everything readable on a white background: the dark panel this used to
    use is the one thing mail clients mangle most, inverting some colours and
    not others, and it was the reason the numbers were unreadable.
    """
    parts = []
    empty_total = sum(r["n"] for r in d["empty_searches"])

    if d["empty_searches"]:
        # Same shape as the stat rows above: count first in its own narrow
        # right-aligned column, place second, so the whole email reads down
        # one column of figures instead of two.
        rows = "".join(
            f'<tr><td width="28" style="padding:4px 10px 4px 0;text-align:right;'
            f'font-size:14px;color:#b45309;font-weight:700;">{r["n"]}</td>'
            f'<td style="padding:4px 0;font-size:14px;color:#111827;">{_place(r)}</td></tr>'
            for r in d["empty_searches"])
        parts.append(_section(
            "Looked here, found nothing", "#b45309",
            f'<table role="presentation" width="100%" style="border-collapse:collapse;'
            f'background:#fffbeb;border-left:3px solid #f59e0b;padding:0;">'
            f'<tr><td style="padding:8px 12px;"><table role="presentation" width="100%" '
            f'style="border-collapse:collapse;">{rows}</table></td></tr></table>',
            "Each one is someone who wanted live music in that town."))

    if d["leads"]:
        rows = "".join(
            f'<div style="padding:5px 0;font-size:14px;color:#111827;">'
            f'<b>{r.get("name") or "A venue"}</b>'
            f'<span style="color:#6b7280;"> \u00b7 {r.get("city") or "\u2014"} \u00b7 '
            f'{r.get("phone") or r.get("email") or "no contact"}</span></div>'
            for r in d["leads"])
        parts.append(_section(
            "A venue raised its hand", "#047857",
            f'<table role="presentation" width="100%" style="border-collapse:collapse;'
            f'background:#ecfdf5;border-left:3px solid #10b981;">'
            f'<tr><td style="padding:8px 12px;">{rows}</td></tr></table>',
            "This is the one to act on today."))

    if d["notify"]:
        rows = "".join(
            f'<div style="padding:4px 0;font-size:14px;color:#111827;">{r["email"]}'
            f'<span style="color:#6b7280;"> \u00b7 {_place(r)}'
            + (f' \u00b7 {r["role"]}' if r.get("role") else "") + "</span></div>"
            for r in d["notify"])
        parts.append(_section("Asked to be told when we launch", "#0e7490", rows))

    if d["places"]:
        # Was one comma-joined run-on line. Eight places in a sentence is a
        # paragraph you have to parse; eight rows is a list you can scan, and
        # it matches the number-left shape used everywhere else in the email.
        rows = "".join(
            f'<tr><td width="28" style="padding:3px 10px 3px 0;text-align:right;'
            f'font-size:14px;color:#6b7280;font-weight:700;">{r["n"]}</td>'
            f'<td style="padding:3px 0;font-size:14px;color:#111827;">{_place(r)}</td></tr>'
            for r in d["places"])
        parts.append(_section(
            "Where they came from", "#6b7280",
            f'<table role="presentation" width="100%" style="border-collapse:collapse;">{rows}</table>'))

    if d["trailer_starts"]:
        watched = (f' and {d["trailer_finished"]} watched it to the end'
                   if d["trailer_finished"] else "")
        parts.append(_section(
            "Trailer", "#6b7280",
            f'<div style="font-size:14px;color:#111827;">'
            f'{d["trailer_starts"]} started it{watched}.</div>'))

    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tbody><tr><td style="padding:40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:560px;margin:0 auto;background-color:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding:32px 40px 20px 40px;border-bottom:1px solid #eee;">
<a href="{site_url}" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding:28px 40px 32px 40px;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">

<div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#9ca3af;font-weight:700;">Yesterday on GigsFill</div>

<table role="presentation" width="100%" style="border-collapse:collapse;margin:14px 0 0;">
{_stat("Visits", d["visits"])}
{_stat("Searches that found nothing", empty_total, "#b45309")}
{_stat("Asked to be told when we launch", len(d["notify"]), "#0e7490")}
{_stat("Venue leads", len(d["leads"]), "#047857")}
</table>

{"".join(parts)}

<div style="margin:34px 0 0;">
<a href="{site_url}/app/admin.html" target="_blank" style="display:inline-block;background:#8b5cf6;color:#ffffff;padding:12px 26px;border-radius:6px;text-decoration:none;font-size:14px;font-weight:600;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">Open the admin panel \u2192</a>
</div>

<!-- Button: the shape the demo-request emails already use, which renders
     correctly in Zoho. The anchor carries its own background — there is no
     table and no cell colour — so the coloured area IS the link's padding
     box and nothing can enlarge it or shift the label inside it. Three
     table-wrapped "bulletproof" variants failed here first: a cell with
     zeroed metrics clipped the label, a height attribute with an ignored
     valign grew the box, and cell padding made it larger still. Copy this
     one; do not reinvent it. -->
<p style="font-size:12px;color:#9ca3af;margin:20px 0 0;line-height:1.6;">Sent only on days something happened \u2014 a silent morning means a quiet day, not a broken scheduler. Your own browsing isn't counted.</p>

</td></tr>
</tbody></table>
</td></tr></tbody></table>"""


def send_daily_digest(db_path, force=False):
    """Gather, decide, send. Returns a short status string for the log."""
    conn = sqlite3.connect(str(db_path))
    try:
        data = gather(conn)
        if not has_anything(data) and not force:
            return "quiet day — nothing sent"

        admin_email = ADMIN_EMAIL_DEFAULT
        site_url = "https://gigsfill.com"
        try:
            row = conn.execute(
                "SELECT setting_value FROM platform_settings "
                "WHERE setting_key='demo_request_admin_email'").fetchone()
            if row and row[0] and "@" in row[0]:
                admin_email = row[0]
            row = conn.execute(
                "SELECT setting_value FROM platform_settings "
                "WHERE setting_key='site_url'").fetchone()
            if row and row[0]:
                site_url = str(row[0]).rstrip("/")
        except Exception:
            pass

        html = build_html(data, site_url)
        subject = f"GigsFill · {data['visits']} visit{'' if data['visits'] == 1 else 's'} yesterday"
        if data["leads"]:
            # The one thing that should pull the email open from the subject line.
            subject = f"GigsFill · a venue raised its hand ({len(data['leads'])})"
        elif data["empty_searches"]:
            top = _place(data["empty_searches"][0])
            subject = f"GigsFill · {data['visits']} visits, nothing to show in {top}"

        from backend.routes.contact import _get_smtp
        from backend.email_service import _smtp_send
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.utils import formataddr

        smtp = dict(_get_smtp() or {})
        mime = MIMEMultipart("alternative")
        mime["Subject"] = subject
        mime["From"] = formataddr(("GigsFill", smtp.get("from_email")
                                   or smtp.get("username") or "noreply@gigsfill.com"))
        mime["To"] = admin_email
        mime.attach(MIMEText(html, "html"))
        _smtp_send(smtp.get("server") or "smtp.gmail.com", int(smtp.get("port") or 587),
                   smtp.get("username") or "", smtp.get("password") or "", mime)
        return f"sent to {admin_email}: {subject}"
    finally:
        conn.close()
